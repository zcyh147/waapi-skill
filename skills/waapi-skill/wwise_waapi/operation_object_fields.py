"""Single-object property and reference declarations, guards and verification."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .builders.metadata import PropertyInfoMetadataRecord
from .builders.properties import PropertyReferenceBuilder
from .metadata_restrictions import condition_values_equal
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_field_dependencies import _apply_reference_activation_dependencies
from .operation_field_metadata import (
    _compound_platform_guid,
    _non_empty_string,
    _read_property_info,
    _require_platform_field_enabled,
    PLATFORM_ARGUMENT_SCHEMA,
)
from .operation_field_values import (
    _has_field,
    _native_snapshot_equal,
    _reference_requirement_matches,
    _reference_value_is_null,
    _reference_value_is_observed,
    _stored_reference_clear_observation,
    _typed_value_equal,
)
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS
from .operation_object_reads import _read_object_id_rows
from .operation_readbacks import (
    field_value as _field_value,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_reference_targets import (
    _require_reference_clear_allowed,
    _require_reference_target_allowed,
)
from .operation_verification import VerificationResult


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.setProperty": spec(
            "object.setProperty",
            "ak.wwise.core.object.setProperty",
            "property-reference",
            "Set one property for the current or an explicit platform using live property metadata and typed readback; Effect Render also previews and verifies its source-proved owner-chain prefix and version-observed clearing suffix.",
            ("object", "property", "value"),
            ("platform", "switch_child_context"),
            argument_contract=_object_contract(
                ("object", "property", "value"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "property": {"type": "string", "minLength": 1},
                    "value": {"description": "JSON scalar accepted only after live property metadata validation."},
                    "platform": PLATFORM_ARGUMENT_SCHEMA,
                    "switch_child_context": {"type": "object", "description": "Gateway-generated owner/child context binding; callers use the disclosed binding handles."},
                },
                optional=("platform", "switch_child_context"),
            ),
            identity_arguments=("object",),
            selection_guidance=_selection_guidance(
                use_when=("Exactly one existing object receives one scalar property value.",),
                avoid_when=(
                    "Several properties, references, objects, children, or imports must change atomically.",
                    "The requested concept is platform link state or an RTPC curve rather than a scalar value.",
                ),
                preferred_over=(("object.set", "the request is one isolated scalar property edit"),),
                choose_instead=(
                    ("object.set", "several ordinary changes must remain in one batch"),
                    ("object.setLinked", "the user asks to link or unlink a platform value"),
                    ("object.setRTPC", "the user asks for an RTPC curve"),
                ),
            ),
        ),
        "object.setReference": spec(
            "object.setReference",
            "ak.wwise.core.object.setReference",
            "property-reference",
            "Set one active reference or clear its directly stored value for the current or an explicit platform; an inherited reference may still apply after a stored clear.",
            ("object", "reference", "target"),
            ("platform",),
            argument_contract=_object_contract(
                ("object", "reference", "target"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "reference": {"type": "string", "minLength": 1},
                    "target": {
                        "oneOf": [
                            IDENTITY_ARGUMENT_SCHEMA,
                            {
                                "type": "null",
                                "description": (
                                    "Explicitly clear the directly stored reference; an inherited reference may still apply. Omitted target is "
                                    "never interpreted as a clear request."
                                ),
                            },
                        ]
                    },
                    "platform": PLATFORM_ARGUMENT_SCHEMA,
                },
                optional=("platform",),
            ),
            identity_arguments=("object", "target"),
            constraints=(
                "target=null is an explicit closed clear operation and is rejected when live metadata contains a notNull restriction",
                "a non-null target is live-resolved and checked against live reference type restrictions",
                "non-null references require their live activation prerequisites already satisfied; use separate Field Handle Previews, or explicit object.set declarations on 2022.1+",
                "childOfReference binds the chosen target parent to the exact controlling reference; explicit atomic reference changes use the declared future parent and both relationships are revalidated and verified",
                "when a prior successful Gateway read returned an exact id for object or target, copy that id exactly; do not retype its path or name",
            ),
            selection_guidance=_selection_guidance(
                use_when=("Exactly one existing object receives one reference set or clear.",),
                avoid_when=(
                    "Several references, fields, objects, or children must change atomically.",
                    "The request changes platform link state instead of the reference target.",
                ),
                preferred_over=(("object.set", "the request is one isolated reference edit"),),
                choose_instead=(
                    ("object.set", "several ordinary changes must remain in one batch"),
                    ("object.setLinked", "the user asks to link or unlink the reference for a platform"),
                ),
            ),
        ),
    }


def prepare(request: OperationRequest, *, arguments: Mapping[str, Any], read: ReadCall):
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    source = _resolve_identity(arguments["object"], role="object", read=read)
    context_binding = arguments.get("switch_child_context")
    if context_binding is not None:
        from .switch_child_context import validate as validate_context
        try:
            if request.operation != "object.setProperty" or context_binding.get("version") != request.version:
                raise ValueError("Context binding operation/version differs")
            context_binding = validate_context(context_binding, read=read)
            if not _same_identity(context_binding["context_id"], source.object):
                raise ValueError("Context binding names another target")
        except (ValueError, TypeError, KeyError, StopIteration) as exc:
            raise OperationContractError("SWITCH_CHILD_CONTEXT_INVALID", str(exc)) from exc
        source = ResolvedObject(identity=source.identity, object=source.object, resolution="switch-child-context", row=context_binding["rows"]["context"])
        metadata["switch_child_context"] = context_binding
    roles["object"] = source
    field_name = "property" if request.operation == "object.setProperty" else "reference"
    field_value = _non_empty_string(arguments[field_name], field=field_name)
    platform = (
        _non_empty_string(arguments.get("platform"), field="platform")
        if "platform" in arguments
        else None
    )
    observation_platform = platform
    if platform is None or not _compound_platform_guid(platform):
        from .edit_history_business import capture_field_read_platform
        metadata["field_read_platform"] = capture_field_read_platform(request.version, platform, read=read)
        if metadata["field_read_platform"]["status"] == "certified":
            observation_platform = metadata["field_read_platform"]["platform_id"]
    info = _read_property_info(read, object_id=source.object, name=field_value,
        reference_kind_version=request.version if request.operation == "object.setReference" else None)
    metadata["field_info"] = info.as_dict()
    if (request.operation == "object.setReference" and request.version == "2025.1" and field_value == "Metadata"
            and source.row.get("type") == "PluginInnerObject" and source.row.get("name") == ""):
        from .documented_list_fields import capture_owned_empty_identity
        typed_rows = _read_object_id_rows(source.object, fields=(*IDENTITY_RETURN_FIELDS, "classId", "owner"), read=read)
        if (len(typed_rows) != 1 or any(typed_rows[0].get(key) != source.row.get(key)
                for key in ("id", "name", "type", "path"))):
            raise OperationContractError("INVALID_READBACK", "Retained reference source changed its exact identity")
        owned = capture_owned_empty_identity(request.version, typed_rows[0], read=read)
        if owned is not None:
            metadata["owned_identity"] = owned
    # Every exact selected field stays bound through prewrite and verify,
    # including dependency-free fields and cleared references. Raw facts
    # distinguish native omission from explicit null/default containers.
    metadata["condition_metadata"] = {
        "object_id": source.object, "platform": platform,
        "fields": [info.as_dict()],
        "native_fields": [{"token": field_value, "metadata": dict(info.raw)}],
    }
    if platform is not None and request.operation == "object.setProperty":
        _require_platform_field_enabled(
            read,
            object_id=source.object,
            field_name=field_value,
            platform=platform,
        )
    activation_requirements: dict[str, Any] = {}
    activation_reference_requirements: dict[str, Any] = {}
    related_conditions: list[dict[str, Any]] = []
    activation_metadata: dict[str, PropertyInfoMetadataRecord] = {}
    override_applicability = {}
    structural_applicability = {}
    if request.operation == "object.setProperty" or arguments["target"] is not None:
        activation_specs: list[dict[str, Any]] = []
        _apply_reference_activation_dependencies(
            info, read=read, object_id=source.object,
            property_specs=activation_specs, property_info_by_name=activation_metadata,
            derived_properties={}, request_path="$.reference",
            wwise_version=request.version, override_applicability=override_applicability,
            structural_applicability=structural_applicability,
            reference_requirements=activation_reference_requirements,
            related_conditions=related_conditions, context_binding=context_binding,
            platform=platform,
        )
        activation_requirements = {spec["name"]: spec["value"] for spec in activation_specs}
        if related_conditions:
            metadata["related_conditions"] = related_conditions
        if info.dependencies:
            metadata["condition_metadata"]["fields"].extend(item.as_dict() for item in activation_metadata.values())
    metadata["condition_metadata"]["override_applicability"] = [proof for proof in override_applicability.values() if proof is not None]
    if request.operation == "object.setReference" and arguments["target"] is None:
        from .reference_applicability import needs_structural_proof, prove
        if needs_structural_proof(info):
            try:
                structural_applicability[info.name] = prove(version=request.version, object_id=source.object,
                    info=info, read=read, platform=platform)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                raise OperationContractError("REFERENCE_APPLICABILITY_UNPROVEN", str(exc)) from exc
    metadata["condition_metadata"]["structural_applicability"] = list(structural_applicability.values())
    clearing_reference = request.operation == "object.setReference" and arguments["target"] is None
    from .constructor_inputs import local_reference_field
    observed_field = (f"@{field_value}" if clearing_reference else
        local_reference_field({"owned_identity": metadata.get("owned_identity")}, field_value))
    from .derived_reference_history import applies as derived_reference, FIELDS as derived_reference_fields, capture_before
    derived_fields = derived_reference_fields if request.operation == "object.setReference" and derived_reference(source.row.get("type"), field_value) else ()
    field_before_result = read(
        OBJECT_GET_URI,
        {"from": {"id": [source.object]}},
        {
            "return": ["id", "path", *derived_fields, observed_field, *([field_value] if clearing_reference else []),
                *activation_requirements, *activation_reference_requirements],
            **({"platform": observation_platform} if observation_platform is not None else {}),
        },
    )
    field_before_rows = _rows(field_before_result)
    if (
        len(field_before_rows) != 1
        or not _same_identity(field_before_rows[0].get("id"), source.object)
        or (clearing_reference and (
            observed_field not in field_before_rows[0] or field_value not in field_before_rows[0]
            or not _reference_value_is_observed(field_before_rows[0].get(observed_field))
            or not _reference_value_is_observed(field_before_rows[0].get(field_value))))
        or (not clearing_reference and not _has_field(field_before_rows[0], field_value))
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            "Property/reference pre-state must return the exact source and requested field.",
            details={"field": field_value, "rows": field_before_rows},
        )
    if derived_fields:
        try:
            metadata["derived_reference_context"] = capture_before(field_before_rows[0], source.row)
        except (ValueError, TypeError) as exc:
            raise OperationContractError("INVALID_READBACK", str(exc)) from exc
    missing_activators = [
        name for name, value in activation_requirements.items()
        if not _has_field(field_before_rows[0], name)
        or not condition_values_equal(_field_value(field_before_rows[0], name), value)
    ]
    if missing_activators:
        raise OperationContractError(
            "REFERENCE_ACTIVATION_REQUIRED",
            "The reference requires separately previewed positioning changes before this single-call reference operation.",
            details={
                "object_id": source.object, "reference": field_value,
                "prerequisite_changes": [
                    {"operation": "object.setProperty", "discovery_meaning": name,
                     "required_value": activation_requirements[name],
                     "selection": "live_discovered_Field_Handle",
                     **({"platform": platform} if platform is not None else {})}
                    for name in missing_activators
                ],
                "recovery": "For each prerequisite, open operation-schema object.setProperty, bind this exact object, discover the stated meaning and copy its Field Handle; Preview, authorize, execute and verify each change. Then create a fresh reference Preview.",
                "atomic_batch_alternative": "object.set" if request.version != "2021.1" else None,
                "mutation_dispatched": False,
            },
        )
    metadata["field_before"] = {
        "field": field_value,
        "value": field_before_rows[0][observed_field] if clearing_reference else _field_value(field_before_rows[0], field_value),
        "platform": platform,
        "row": field_before_rows[0],
        "observation_platform": observation_platform,
        **({"activation_requirements": activation_requirements} if activation_requirements else {}),
        **({"activation_reference_requirements": activation_reference_requirements} if activation_reference_requirements else {}),
    }
    if clearing_reference:
        metadata["field_before"]["reference_observation"] = _stored_reference_clear_observation(field_value)
        metadata["field_before"]["resolved_value"] = field_before_rows[0][field_value]
    if request.operation == "object.setProperty":
        from .effect_render_conditions import prepare_property, EffectRenderConditionError
        try:
            render_chains = prepare_property(object_id=source.object, field=field_value,
                value=arguments["value"], version=request.version, platform=observation_platform, read=read)
            if render_chains:
                metadata["effect_render_chains"] = render_chains
        except EffectRenderConditionError as exc:
            raise OperationContractError(exc.code, str(exc), details=exc.details) from exc
        preview = PropertyReferenceBuilder(version=request.version).set_property(
            object=source,
            property=field_value,
            value=arguments["value"],
            property_info=info,
            property_enabled=None,
            platform=platform,
        )
        verification = {
            "kind": "same-guid-property",
            **({"activation_requirements": activation_requirements} if activation_requirements else {}),
            **({"activation_reference_requirements": activation_reference_requirements} if activation_reference_requirements else {}),
            "object_id": source.object,
            "field": field_value,
            "expected_value": arguments["value"],
            "metadata_type": info.type,
            "platform": platform,
            "observation_platform": observation_platform,
        }
    else:
        target_payload = arguments["target"]
        target = (
            _resolve_identity(target_payload, role="target", read=read)
            if target_payload is not None
            else None
        )
        if target is None:
            _require_reference_clear_allowed(info)
        else:
            roles["target"] = target
            reference_conditions = []
            _require_reference_target_allowed(info, target, source_id=source.object, read=read,
                platform=platform, conditions=reference_conditions, wwise_version=request.version, allow_playlist_slot=True)
            if reference_conditions:
                metadata["reference_target_conditions"] = reference_conditions
        preview = PropertyReferenceBuilder(version=request.version).set_reference(
            object=source,
            reference=field_value,
            target=target,
            reference_info=info,
            platform=platform,
        )
        verification = {
            "kind": "same-guid-reference",
            **({"activation_requirements": activation_requirements} if activation_requirements else {}),
            **({"activation_reference_requirements": activation_reference_requirements} if activation_reference_requirements else {}),
            "object_id": source.object,
            "field": field_value,
            "expected_target_id": (
                target.object if target is not None else None
            ),
            "expected_clear": target is None,
            **({"reference_observation": _stored_reference_clear_observation(field_value)} if target is None else {}),
            "platform": platform,
            "observation_platform": observation_platform,
        }
    cleanup = {"kind": "restore-pre-state", "snapshot": dict(source.row), "field_metadata": info.as_dict()}
    return preview, roles, metadata, verification, cleanup


def guard(*, pre_state, roles, clear_field, read_call, readbacks, assertions):
    field_before = pre_state.get("field_before") if isinstance(pre_state, Mapping) else None
    source = roles.get("object") if isinstance(roles, Mapping) else None
    if isinstance(field_before, Mapping) and isinstance(source, Mapping):
        field_name = field_before.get("field")
        object_id = source.get("object")
        if isinstance(field_name, str) and object_id is not None:
            args = {"from": {"id": [object_id]}}
            activation_requirements = field_before.get("activation_requirements", {})
            activation_reference_requirements = field_before.get("activation_reference_requirements", {})
            from .constructor_inputs import local_reference_field
            observed_field = (f"@{field_name}" if clear_field is not None else
                local_reference_field({"owned_identity": pre_state.get("owned_identity")}, field_name))
            from .derived_reference_history import applies as derived_reference, FIELDS as derived_reference_fields, matches as derived_reference_matches
            derived_fields = derived_reference_fields if derived_reference(source.get("row", {}).get("type"), field_name) else ()
            options = {"return": ["id", "path", *derived_fields, observed_field, *([field_name] if clear_field is not None else []),
                *activation_requirements, *activation_reference_requirements]}
            platform = field_before.get("observation_platform", field_before.get("platform"))
            if platform is not None:
                if not isinstance(platform, str) or not platform:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Field precondition platform is malformed.",
                    )
                options["platform"] = platform
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Field precondition readback must be an object.")
            rows = _rows(result)
            readbacks.append({"role": "object-field", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            actual = (rows[0].get(observed_field) if clear_field is not None else _field_value(rows[0], field_name)) if len(rows) == 1 else None
            assertions.append(
                {
                    "name": f"object.{field_name} pre-state unchanged",
                    "passed": len(rows) == 1 and _same_identity(rows[0].get("id"), object_id)
                        and (observed_field in rows[0] if clear_field is not None else _has_field(rows[0], field_name))
                        and (_native_snapshot_equal(actual, field_before.get("value"))
                            if clear_field is not None else actual == field_before.get("value")),
                    "evidence": {"expected": field_before.get("value"), "actual": actual, "rows": rows},
                }
            )
            if derived_fields:
                context = pre_state.get("derived_reference_context")
                assertions.append({"name": "derived reference identity/controller frame unchanged; legacy Preview requires refresh",
                    "passed": isinstance(context, Mapping) and len(rows) == 1 and derived_reference_matches(context, rows[0]),
                    "evidence": {"expected": context, "rows": rows}})
            if clear_field is not None:
                assertions.append({"name": "reference clear inherited context unchanged",
                    "passed": len(rows) == 1 and field_name in rows[0]
                        and _native_snapshot_equal(rows[0][field_name], field_before["resolved_value"]),
                    "evidence": {"expected": field_before["resolved_value"], "rows": rows}})

            for name, expected in activation_requirements.items():
                actual = _field_value(rows[0], name) if len(rows) == 1 else None
                assertions.append({
                    "name": f"reference activation {name} unchanged",
                    "passed": len(rows) == 1 and _same_identity(rows[0].get("id"), object_id)
                              and _has_field(rows[0], name) and condition_values_equal(actual, expected),
                    "evidence": {"expected": expected, "actual": actual},
                })
            for name, expected in activation_reference_requirements.items():
                assertions.append({"name": f"reference prerequisite {name} unchanged",
                    "passed": len(rows) == 1 and _same_identity(rows[0].get("id"), object_id)
                              and _reference_requirement_matches(rows[0], name, expected),
                    "evidence": {"expected": expected, "rows": rows}})


def verify_property(*, plan, read_object, check):
    field_name = str(plan.get("field"))
    platform = plan.get("observation_platform", plan.get("platform"))
    activation_requirements = plan.get("activation_requirements", {})
    activation_reference_requirements = plan.get("activation_reference_requirements", {})
    rows = read_object(
        object_id=plan.get("object_id"),
        fields=("id", "path", field_name, *activation_requirements, *activation_reference_requirements),
        platform=platform if isinstance(platform, str) else None,
    )
    check("property target resolves exactly once", len(rows) == 1, rows)
    if len(rows) == 1:
        actual = _field_value(rows[0], field_name)
        expected = plan.get("expected_value")
        check(
            "property value matches metadata type",
            _same_identity(rows[0].get("id"), plan.get("object_id"))
            and _has_field(rows[0], field_name)
            and _typed_value_equal(actual, expected, str(plan.get("metadata_type", ""))),
            {"actual": actual, "expected": expected, "metadata_type": plan.get("metadata_type")},
        )
        for name, expected_value in activation_requirements.items():
            check(f"property activation {name} remains satisfied",
                  _has_field(rows[0], name) and condition_values_equal(_field_value(rows[0], name), expected_value),
                  {"expected": expected_value, "actual": _field_value(rows[0], name)})
        for name, expected_value in activation_reference_requirements.items():
            check(f"reference prerequisite {name} remains satisfied",
                  _reference_requirement_matches(rows[0], name, expected_value),
                  {"expected": expected_value, "actual": _field_value(rows[0], name)})


def verify_reference(*, plan, operation, pre_state, read_object, check, clear_field, assertions, readbacks):
    field_name = str(plan.get("field"))
    from .constructor_inputs import local_reference_field, local_reference_value
    observed_field = (f"@{field_name}" if clear_field is not None else
        local_reference_field({"owned_identity": pre_state.get("owned_identity")}, field_name))
    platform = plan.get("observation_platform", plan.get("platform"))
    activation_requirements = plan.get("activation_requirements", {})
    activation_reference_requirements = plan.get("activation_reference_requirements", {})
    from .derived_reference_history import applies as derived_reference, FIELDS as derived_reference_fields, witness as derived_reference_witness
    derived_fields = derived_reference_fields if derived_reference(pre_state.get("object", {}).get("type"), field_name) else ()
    rows = read_object(
        object_id=plan.get("object_id"),
        fields=("id", "path", *derived_fields, observed_field, *([field_name] if clear_field is not None else []),
            *activation_requirements, *activation_reference_requirements),
        platform=platform if isinstance(platform, str) else None,
    )
    check("reference source resolves exactly once", len(rows) == 1, rows)
    if derived_fields and len(rows) == 1:
        try:
            assertions.append(derived_reference_witness(rows[0], pre_state))
        except (ValueError, TypeError) as exc:
            check("derived reference actual identity/controller frame is observed", False, {"error": str(exc)})
    if len(rows) == 1:
        raw_actual = rows[0].get(observed_field) if clear_field is not None else _field_value(rows[0], field_name)
        projection_matches = (
            _same_identity(rows[0].get("id"), plan.get("object_id"))
            and (observed_field in rows[0] if clear_field is not None else _has_field(rows[0], field_name))
        )
        actual = _reference_identity(local_reference_value({"owned_identity": pre_state.get("owned_identity")}, field_name, raw_actual))
        expected = plan.get("expected_target_id")
        expected_clear = plan.get("expected_clear") is True
        if expected_clear:
            check(
                "stored reference is cleared; an inherited reference may still apply",
                projection_matches and _reference_value_is_null(raw_actual),
                {"actual": raw_actual, "expected": None, "value_source": "local_stored",
                    "resolved_reference": rows[0].get(field_name), "resolved_reference_present": field_name in rows[0]},
            )
        elif actual is None:
            return VerificationResult(
                operation,
                "indeterminate",
                tuple(assertions),
                tuple(readbacks),
                "Wwise did not expose a canonical target identity for the reference readback.",
            )
        else:
            check(
                "reference target matches",
                projection_matches and _same_identity(actual, expected),
                {"actual": actual, "expected": expected},
            )
    if len(rows) == 1:
        for name, expected_value in activation_requirements.items():
            check(f"reference activation {name} remains satisfied",
                  _has_field(rows[0], name) and condition_values_equal(_field_value(rows[0], name), expected_value),
                  {"expected": expected_value, "actual": _field_value(rows[0], name)})
        for name, expected_value in activation_reference_requirements.items():
            check(f"reference prerequisite {name} remains satisfied",
                  _reference_requirement_matches(rows[0], name, expected_value),
                  {"expected": expected_value, "actual": _field_value(rows[0], name)})
