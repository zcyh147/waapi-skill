"""Prepare, guard and verify the exact versioned placement of one new plug-in."""

from __future__ import annotations

from typing import Any, Callable, Mapping, NoReturn, Sequence, TypeVar

from .builders.common import SemanticPreview
from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .builders.metadata import parse_get_types_result
from .metadata_restrictions import condition_values_equal
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_effect_placement import _observe_effect_shareset_placement
from .operation_field_metadata import (
    _read_property_info,
    _require_object_property_value,
    _require_object_reference_metadata,
    PLATFORM_ARGUMENT_SCHEMA,
)
from .operation_field_values import _has_field, _reference_requirement_matches
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA
from .operation_object_reads import (
    _dedupe_fields,
    _PLUGIN_GUID,
    _read_object_list_rows_with_evidence,
    OBJECT_GET_TYPES_URI,
)
from .operation_plugin import (
    bind_plugin_name,
    build_plugin_creation_plan,
    normalize_plugin_creation,
    PLUGIN_2022_EFFECT_TARGET_READBACK_FIELDS,
    PLUGIN_EFFECT_SLOT_READBACK_FIELDS,
    plugin_name_policy,
    plugin_property_metadata_requests,
    plugin_verification_fields,
    PluginCreationDescriptor,
    PluginOperationContractError,
    SUPPORTED_PLUGIN_VERSIONS,
    validate_plugin_property_metadata,
    validate_plugin_target,
    ValidatedPluginProperty,
    verify_created_plugin_row,
    WWISE_2022_EFFECT_FIELDS,
)
from .operation_preview import _closed_operation_preview, OBJECT_SET_URI
from .operation_readbacks import (
    field_value as _field_value,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_reference_targets import _require_reference_target_allowed
from .operation_verification import _execution_payload, _verification, VerificationResult


_Spec = TypeVar("_Spec")
_PLUGIN_PROPERTY_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "value"],
    "additionalProperties": False,
    "properties": {
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "description": (
                "Exact plug-in property name. The Skill validates it with a "
                "classId-scoped live getPropertyInfo read."
            ),
        },
        "value": {
            "oneOf": [
                {"type": "string"},
                {"type": "integer"},
                {"type": "number"},
                {"type": "boolean"},
            ],
            "description": (
                "Finite JSON scalar accepted only after live getPropertyInfo "
                "name/type validation."
            )
        },
    },
}
_PLUGIN_CREATION_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["kind", "name", "class_id"],
    "optional": ["notes", "platform", "language", "properties", "placement", "references"],
    "additionalProperties": False,
    "properties": {
        "kind": {"type": "string", "enum": ["source", "effect", "sink", "metadata"]},
        "references": {
            "type": "array", "maxItems": 32,
            "items": {
                "type": "object", "required": ["name", "target"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "target": IDENTITY_ARGUMENT_SCHEMA,
                },
            },
        },
        "placement": {"type": "string", "enum": ["owner", "shareset"], "default": "owner"},
        "name": {"type": "string", "minLength": 1, "maxLength": 255},
        "class_id": {
            "type": "integer",
            "minimum": 1,
            "maximum": 4_294_967_295,
            "description": (
                "Exact uint32 Wwise plug-in classId. It is never inferred from "
                "a display name."
            ),
        },
        "notes": {
            "type": "string",
            "maxLength": 64 * 1024,
            "x-maxUtf8Bytes": 64 * 1024,
        },
        "platform": PLATFORM_ARGUMENT_SCHEMA,
        "language": {
            "type": "string",
            "minLength": 1,
            "maxLength": 255,
            "description": (
                "Exact Wwise Source language, such as SFX; accepted only when "
                "kind is source."
            ),
        },
        "properties": {
            "type": "array",
            "maxItems": 32,
            "items": _PLUGIN_PROPERTY_ARGUMENT_SCHEMA,
        },
    },
}


def _raise_plugin_operation_error(exc: PluginOperationContractError) -> NoReturn:
    raise OperationContractError(
        exc.error_code,
        str(exc),
        details=exc.details,
    ) from exc


def _plugin_guid(value: Any, *, field: str, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if isinstance(value, Mapping):
        if "id" not in value or not isinstance(value["id"], str):
            raise OperationContractError("INVALID_READBACK", f"{field} must expose a canonical reference id.")
        value = value.get("id")
    if value == "{00000000-0000-0000-0000-000000000000}" and allow_none:
        return None
    if not isinstance(value, str) or not _PLUGIN_GUID.fullmatch(value):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{field} must expose one canonical Wwise GUID.",
            details={"field": field, "value": value},
        )
    return value


def _sealed_plugin_property_validation(
    value: Any,
    *,
    descriptor: PluginCreationDescriptor,
) -> tuple[ValidatedPluginProperty, ...]:
    """Rehydrate the immutable property/type bindings without trusting JSON."""

    if not isinstance(value, list):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin property validation must be an ordered array.",
        )
    if len(value) != len(descriptor.fields):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin property validation count does not match the "
            "immutable descriptor.",
            details={
                "expected": len(descriptor.fields),
                "actual": len(value),
            },
        )

    validated: list[ValidatedPluginProperty] = []
    for index, (raw_row, requested) in enumerate(
        zip(value, descriptor.fields)
    ):
        if (
            not isinstance(raw_row, Mapping)
            or set(raw_row) != {"name", "value", "metadata_type"}
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin property validation row is malformed.",
                details={"index": index, "row": raw_row},
            )
        name = raw_row.get("name")
        metadata_type = raw_row.get("metadata_type")
        raw_value = raw_row.get("value")
        if (
            name != requested.name
            or type(raw_value) is not type(requested.value)
            or raw_value != requested.value
            or not isinstance(metadata_type, str)
            or not metadata_type
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin property validation does not match the "
                "immutable descriptor.",
                details={
                    "index": index,
                    "expected": requested.as_dict(),
                    "actual": dict(raw_row),
                },
            )
        validated.append(
            ValidatedPluginProperty(
                name=requested.name,
                value=requested.value,
                metadata_type=metadata_type,
            )
        )

    try:
        canonical = validate_plugin_property_metadata(
            descriptor,
            (
                [
                    {"name": item.name, "type": item.metadata_type}
                    for item in validated
                ]
                if validated
                else None
            ),
        )
    except PluginOperationContractError as exc:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin property validation is not a valid sealed "
            "classId-scoped binding.",
            details=exc.as_dict(),
        ) from exc
    if tuple(validated) != canonical:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin property validation is not canonical.",
        )
    return canonical


def _normalize_plugin_source_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    target_id: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    normalized: list[dict[str, Any]] = []
    for index, row_value in enumerate(rows):
        row = dict(row_value)
        object_type = row.get("type")
        if not isinstance(object_type, str) or not object_type:
            raise OperationContractError(
                "INVALID_READBACK",
                "Every direct child row must expose a type while Source plug-in pre-state is captured.",
                details={"index": index, "row": row},
            )
        if object_type != "Source":
            continue
        object_id = _plugin_guid(row.get("id"), field=f"source_children[{index}].id")
        name = row.get("name")
        if not isinstance(name, str):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every Source plug-in pre-state row must expose a name.",
                details={"index": index, "row": row},
            )
        parent = _plugin_guid(
            row.get("parent"),
            field=f"source_children[{index}].parent",
        )
        if not _same_identity(parent, target_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "A direct Source child readback reported a different parent.",
                details={
                    "index": index,
                    "expected_parent": target_id,
                    "actual_parent": parent,
                    "row": row,
                },
            )
        normalized.append(
            {
                "id": object_id,
                "name": name,
                "type": object_type,
                "parent": parent,
            }
        )
    normalized.sort(key=lambda row: str(row["id"]).casefold())
    ids = [str(row["id"]) for row in normalized]
    if len({value.casefold() for value in ids}) != len(ids):
        raise OperationContractError(
            "INVALID_READBACK",
            "Source plug-in pre-state contains duplicate GUIDs.",
            details={"rows": normalized},
        )
    return normalized, ids


def _read_plugin_prestate(
    *,
    version: str,
    target_id: str,
    descriptor: PluginCreationDescriptor,
    read: ReadCall,
    target_type: str | None = None,
) -> dict[str, Any]:
    catalog = parse_get_types_result(read(OBJECT_GET_TYPES_URI, {}, {}))
    plugins = [row for row in catalog if row.class_id == descriptor.class_id
               and row.type.casefold() == descriptor.object_type.casefold()]
    if len(plugins) != 1:
        raise OperationContractError("PLUGIN_TYPE_UNAVAILABLE", "The selected plug-in class and kind are no longer available.")
    plugin_type = plugins[0].as_dict()
    if descriptor.kind == "metadata" and descriptor.placement == "owner":
        from .metadata_plugin_placement import observe_metadata_placement
        try:
            snapshot = observe_metadata_placement(version, target_id, target_type, read=read)
            if len(snapshot["guard"]["members"]) >= 128:
                raise ValueError("Metadata append would exceed the complete 128-member observation bound")
        except (ValueError, KeyError, TypeError) as exc:
            raise OperationContractError("INVALID_METADATA_PLACEMENT", str(exc)) from exc
        return {**snapshot, "plugin_type": plugin_type}
    if descriptor.placement == "shareset":
        args = {"from": {"id": [target_id]}, "transform": [{"select": ["children"]}]}
        options = {"return": ["id", "name", "type", "parent"]}
        rows = _rows(read(OBJECT_GET_URI, args, options))
        normalized = []
        for row in rows:
            child_id = _plugin_guid(row.get("id"), field="shareset_child.id")
            parent_id = _plugin_guid(row.get("parent"), field="shareset_child.parent")
            if not _same_identity(parent_id, target_id) or not isinstance(row.get("name"), str) or not isinstance(row.get("type"), str):
                raise OperationContractError("INVALID_READBACK", "ShareSet children must expose exact names, types, and parent bindings.")
            if row["name"].casefold() in {name.casefold() for name in plugin_name_policy(descriptor, version=version)["accepted_names"]}:
                raise OperationContractError("SHARESET_NAME_CONFLICT", "The Effects Work Unit already contains the requested name.")
            normalized.append({"id": child_id, "name": row["name"], "type": row["type"], "parent": parent_id})
        normalized.sort(key=lambda row: row["id"].casefold())
        ids = [row["id"] for row in normalized]
        if len({value.casefold() for value in ids}) != len(ids):
            raise OperationContractError("INVALID_READBACK", "ShareSet children contain duplicate identities.")
        return {"kind": "shareset_children", "uri": OBJECT_GET_URI, "args": args, "options": options,
                "rows": normalized, "plugin_type": plugin_type, "preexisting_plugin_ids": ids,
                **({"effect_shareset_placement": _observe_effect_shareset_placement(target_id, catalog=catalog, read=read, platform=descriptor.platform)}
                   if descriptor.kind == "effect" and target_type == "Folder" else {})}

    if descriptor.kind == "source":
        fields = ("id", "name", "type", "parent")
        args = {
            "from": {"id": [target_id]},
            "transform": [{"select": ["children"]}],
        }
        options = {"return": list(fields)}
        result = read(OBJECT_GET_URI, args, options)
        rows = _rows(result)
        normalized_rows, ids = _normalize_plugin_source_rows(
            rows,
            target_id=target_id,
        )
        return {
            "kind": "source_children",
            "plugin_type": plugin_type,
            "uri": OBJECT_GET_URI,
            "args": args,
            "options": options,
            "rows": normalized_rows,
            "preexisting_plugin_ids": ids,
        }

    if version == "2022.1":
        fields = ("id", *WWISE_2022_EFFECT_FIELDS)
        args = {"from": {"id": [target_id]}}
        options = {"return": list(fields)}
        result = read(OBJECT_GET_URI, args, options)
        rows = _rows(result)
        if len(rows) != 1 or not _same_identity(rows[0].get("id"), target_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "Wwise 2022.1 fixed Effect pre-state must return the target exactly once.",
                details={"target_id": target_id, "rows": rows},
            )
        fixed_effects: dict[str, str | None] = {}
        for field_name in WWISE_2022_EFFECT_FIELDS:
            if field_name not in rows[0]:
                raise OperationContractError(
                    "INVALID_READBACK",
                    "Wwise 2022.1 fixed Effect pre-state omitted a requested slot.",
                    details={
                        "field": field_name,
                        "required_fields": list(WWISE_2022_EFFECT_FIELDS),
                        "row": rows[0],
                    },
                )
            fixed_effects[field_name] = _plugin_guid(
                rows[0].get(field_name),
                field=f"fixed_effects.{field_name}",
                allow_none=True,
            )
        ids = [
            value
            for value in fixed_effects.values()
            if isinstance(value, str)
        ]
        if len({value.casefold() for value in ids}) != len(ids):
            raise OperationContractError(
                "INVALID_READBACK",
                "Wwise 2022.1 fixed Effect pre-state contains duplicate plug-in GUIDs.",
                details={"fixed_effects": fixed_effects},
            )
        return {
            "kind": "fixed_effect_references",
            "plugin_type": plugin_type,
            "uri": OBJECT_GET_URI,
            "args": args,
            "options": options,
            "fixed_effects": fixed_effects,
            "preexisting_plugin_ids": ids,
        }

    fields = PLUGIN_EFFECT_SLOT_READBACK_FIELDS
    rows, effect_readbacks = _read_object_list_rows_with_evidence(
        target_id,
        "Effects",
        fields=fields,
        read=read,
        platform=descriptor.platform,
        context="plugin-effect-slots",
        # Wwise can omit an empty, requested object-list accessor.  This is a
        # fixed, operation-owned list token rather than caller-authored input.
        allow_missing_empty=True,
    )
    owner_readback = effect_readbacks[0]
    normalized_slots: list[dict[str, Any]] = []
    plugin_ids: list[str] = []
    for index, row_value in enumerate(rows):
        row = dict(row_value)
        if row.get("type") != "EffectSlot":
            raise OperationContractError(
                "INVALID_READBACK",
                "The @Effects pre-state must contain only EffectSlot rows.",
                details={"index": index, "row": row},
            )
        slot_id = _plugin_guid(row.get("id"), field=f"effect_slots[{index}].id")
        parent_id = _plugin_guid(
            row.get("parent", row.get("owner")),
            field=f"effect_slots[{index}].parent",
        )
        owner_id = _plugin_guid(
            row.get("owner"),
            field=f"effect_slots[{index}].owner",
        )
        if not _same_identity(parent_id, target_id) or not _same_identity(
            owner_id,
            target_id,
        ):
            raise OperationContractError(
                "INVALID_READBACK",
                "An EffectSlot pre-state row is not owned by the resolved target.",
                details={
                    "index": index,
                    "target_id": target_id,
                    "parent": parent_id,
                    "owner": owner_id,
                    "row": row,
                },
            )
        effect_id = _plugin_guid(
            row.get("@Effect"),
            field=f"effect_slots[{index}].@Effect",
            allow_none=True,
        )
        if effect_id is not None:
            plugin_ids.append(effect_id)
        normalized_slots.append(
            {
                "id": slot_id,
                "name": row.get("name"),
                "type": "EffectSlot",
                "parent": parent_id,
                "owner": owner_id,
                "@Effect": effect_id,
            }
        )
    normalized_slots.sort(key=lambda row: str(row["id"]).casefold())
    slot_ids = [str(row["id"]) for row in normalized_slots]
    if (
        len({value.casefold() for value in slot_ids}) != len(slot_ids)
        or len({value.casefold() for value in plugin_ids}) != len(plugin_ids)
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            "The @Effects pre-state contains duplicate slot or plug-in GUIDs.",
            details={"effect_slots": normalized_slots},
        )
    return {
        "kind": "effect_slots",
        "plugin_type": plugin_type,
        "uri": OBJECT_GET_URI,
        "args": owner_readback["args"],
        "options": owner_readback["options"],
        "effect_slots": normalized_slots,
        "preexisting_plugin_ids": sorted(plugin_ids, key=str.casefold),
    }


def _single_plugin_result_object(
    value: Any,
    *,
    collection: str,
) -> dict[str, Any]:
    if isinstance(value, Mapping):
        rows = [dict(value)]
    elif isinstance(value, list) and all(isinstance(row, Mapping) for row in value):
        rows = [dict(row) for row in value]
    else:
        raise OperationContractError(
            "INVALID_PLUGIN_RESULT",
            "object.set plug-in result collection must be one object or an array of objects.",
            details={"collection": collection, "value": value},
        )
    if len(rows) != 1:
        raise OperationContractError(
            "AMBIGUOUS_PLUGIN_RESULT",
            "object.set plug-in result must contain exactly one created object.",
            details={"collection": collection, "rows": rows},
        )
    _plugin_guid(rows[0].get("id"), field=f"result.{collection}.id")
    return rows[0]


def _extract_plugin_result_binding(
    payload: Mapping[str, Any],
    *,
    target_id: str,
    descriptor: PluginCreationDescriptor,
    placement: Mapping[str, Any],
    version: str,
) -> dict[str, Any]:
    raw_associations = payload.get("objects")
    if not isinstance(raw_associations, list) or not all(
        isinstance(row, Mapping) for row in raw_associations
    ):
        raise OperationContractError(
            "INVALID_PLUGIN_RESULT",
            "object.set result must contain an objects array of parent associations.",
            details={"result": dict(payload)},
        )
    associations = [
        dict(row)
        for row in raw_associations
        if _same_identity(row.get("id"), target_id)
    ]
    if len(associations) != 1 or len(raw_associations) != 1:
        raise OperationContractError(
            "AMBIGUOUS_PLUGIN_RESULT",
            "object.set result must bind exactly one association to the sealed target.",
            details={
                "target_id": target_id,
                "association_count": len(raw_associations),
                "matching_associations": associations,
            },
        )
    association = associations[0]
    collection = placement.get("collection")
    if not isinstance(collection, str) or not collection:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Plug-in verification placement lacks a result collection.",
        )
    if collection not in association:
        raise OperationContractError(
            "MISSING_PLUGIN_RESULT",
            "object.set result omitted the reviewed plug-in result collection.",
            details={
                "collection": collection,
                "association": association,
            },
        )
    created = _single_plugin_result_object(
        association[collection],
        collection=collection,
    )
    expected_type = (
        "MetadataSlot" if placement.get("kind") == "metadata_slot_append" else
        "EffectSlot"
        if placement.get("kind") == "effect_slot_append"
        else descriptor.object_type
    )
    result_type = created.get("type")
    if result_type is not None and result_type != expected_type and not (expected_type == "MetadataSlot" and result_type == "PluginInnerObject"):
        raise OperationContractError(
            "PLUGIN_RESULT_TYPE_MISMATCH",
            "object.set returned a different created object type.",
            details={
                "expected": expected_type,
                "actual": result_type,
                "created": created,
            },
        )
    expected_name = "" if expected_type in {"EffectSlot", "MetadataSlot"} else descriptor.name
    result_name = created.get("name")
    if result_name is not None:
        try:
            if expected_type in {"EffectSlot", "MetadataSlot"}:
                if result_name != expected_name:
                    raise PluginOperationContractError("PLUGIN_NAME_MISMATCH", "Created owned slot must remain unnamed.")
            else:
                bind_plugin_name(descriptor, version=version, actual_name=result_name)
        except PluginOperationContractError as exc:
            raise OperationContractError("PLUGIN_RESULT_NAME_MISMATCH",
                "object.set returned a different created object name.",
                details={"expected": expected_name, "actual": result_name, "created": created,
                         "name_binding": exc.as_dict()}) from exc
    return {
        "association": association,
        "created": created,
        "created_id": created["id"],
        "expected_type": expected_type,
    }


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.createPlugin": spec(
            "object.createPlugin",
            OBJECT_SET_URI,
            "object-mutation",
            (
                "Create one owner-local Source/Effect, source-certified Metadata List instance, or independent Effect, Sink, or Metadata ShareSet through "
                "the version-correct Wwise object topology with a live Type Handle."
            ),
            ("target", "plugin"),
            argument_contract=_object_contract(
                ("target", "plugin"),
                {
                    "target": IDENTITY_ARGUMENT_SCHEMA,
                    "plugin": _PLUGIN_CREATION_ARGUMENT_SCHEMA,
                },
            ),
            identity_arguments=("target",),
            constraints=(
                "target resolves live to exactly one canonical object before preview",
                "the Gateway resolves the class_id from a live discovered Type Handle",
                "every requested property is validated by classId-scoped live getPropertyInfo metadata",
                "Source plug-ins are create-only children of Sound or Voice targets",
                "Wwise 2022.1 owner Effects use the first proven-empty @Effect0 through @Effect3 reference",
                "Wwise 2023.1 and later owner Effects append one EffectSlot and verify its @Effect reference",
                "Wwise 2025.1 owner Metadata appends one source-certified MetadataSlot/custom reference; exact owner/class, ordered prior slots and references are revalidated and independently checked",
                "Wwise 2022.1-2024.1 Metadata appends one selected-class direct List member with exact ordered preservation and field checks; intrinsic owner/parent readback remains observation-only and is disclosed before authorization",
                "independent ShareSets verify parent/class/name/fields and sibling preservation; Effect placement additionally admits a fresh source-proven Folder beneath an Effects Work Unit, while Sink and Metadata require their matching Work Unit",
                "pre-existing plug-in identities are sealed before dispatch; replacement, raw replaceAll, and caller-authored object.set payloads are rejected",
                "the returned association and post-read id/name/type/classId/parent/owner must bind uniquely to the immutable plan",
            ),
            supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user asks to attach a local Source/Effect or create an independent Effect, Sink or Metadata ShareSet from live plug-in discovery.",
                ),
                avoid_when=(
                    "The request is ordinary object creation with no plug-in semantics.",
                    "The Agent would have to guess a classId from a display name.",
                ),
                preferred_over=(
                    ("object.create", "the requested object is a Source or Effect plug-in"),
                    ("object.set", "the requested list mutation is plug-in creation"),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[
    SemanticPreview,
    dict[str, ResolvedObject],
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
]:
    try:
        descriptor = normalize_plugin_creation(arguments.get("plugin"))
    except PluginOperationContractError as exc:
        _raise_plugin_operation_error(exc)

    target = _resolve_identity(arguments.get("target"), role="target", read=read)
    if not isinstance(target.object, str) or not _PLUGIN_GUID.fullmatch(target.object):
        raise OperationContractError(
            "INVALID_READBACK",
            "object.createPlugin target must resolve to a canonical Wwise GUID.",
            details={"target": target.as_dict()},
        )
    target_type = target.row.get("type")
    if not isinstance(target_type, str) or not target_type:
        raise OperationContractError(
            "INVALID_READBACK",
            "object.createPlugin target readback must expose a type.",
            details={"target": target.as_dict()},
        )

    try:
        validate_plugin_target(descriptor, target_type=target_type, target_path=target.row.get("path"))
    except PluginOperationContractError as exc:
        _raise_plugin_operation_error(exc)

    property_metadata: list[dict[str, Any]] = []
    property_infos = []
    reference_roles = {}
    reference_conditions = []
    for metadata_request in plugin_property_metadata_requests(descriptor):
        raw_args = metadata_request["args"]
        info = _read_property_info(
            read,
            class_id=descriptor.class_id,
            name=str(raw_args["property"]),
        )
        selected = next(prop for prop in descriptor.fields if prop.name == str(raw_args["property"]))
        if selected in descriptor.references:
            _require_object_reference_metadata(info, allow_hierarchy=True)
            resolved = _resolve_identity({"kind": "id", "value": selected.value}, role="plugin.reference." + selected.name, read=read)
            _require_reference_target_allowed(info, resolved, read=read, conditions=reference_conditions,
                platform=descriptor.platform, wwise_version=request.version)
            reference_roles["plugin.reference." + selected.name] = resolved
        else:
            _require_object_property_value(info, selected.value)
        property_infos.append(info)
        property_metadata.append(info.as_dict())

    default_evidence = []
    if any(info.dependencies for info in property_infos):
        from .new_object_defaults import class_default_evidence, NewObjectDefaultError
        try:
            evidence = class_default_evidence(
                infos=tuple(property_infos), scope={"classId": descriptor.class_id}, read_call=read,
                supplied_values={prop.name: prop.value for prop in descriptor.properties},
                supplied_references={ref.name: ref.value for ref in descriptor.references},
                validate_scalar=_require_object_property_value,
            )
            if evidence["derived_properties"]:
                raise NewObjectDefaultError("Declare the disclosed plugin prerequisite explicitly in this creation Preview.",
                    error_code="REFERENCE_ACTIVATION_REQUIRED", details={"prerequisites": evidence["derived_properties"], "mutation_dispatched": False})
            default_evidence.append(evidence)
        except NewObjectDefaultError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc

    plugin_prestate = _read_plugin_prestate(
        version=request.version,
        target_id=target.object,
        descriptor=descriptor,
        read=read,
        target_type=target_type,
    )
    fixed_effects = (
        plugin_prestate.get("fixed_effects")
        if plugin_prestate.get("kind") == "fixed_effect_references"
        else None
    )
    try:
        plugin_plan = build_plugin_creation_plan(
            version=request.version,
            target_id=target.object,
            target_type=target_type,
            target_path=target.row.get("path"),
            request=descriptor,
            property_metadata=property_metadata or None,
            effect_slots_2022=(
                fixed_effects
                if isinstance(fixed_effects, Mapping)
                else None
            ),
        )
    except PluginOperationContractError as exc:
        _raise_plugin_operation_error(exc)

    plan_payload = plugin_plan.as_dict()
    preview = _closed_operation_preview(
        uri=OBJECT_SET_URI,
        args=plugin_plan.dispatch_args,
        options={},
        version=request.version,
        family="object-mutation",
        metadata={
            "closed_plugin_creation": True,
            "plugin_kind": descriptor.kind,
            "plugin_class_id": descriptor.class_id,
            "placement": dict(plugin_plan.placement),
            "create_only": True,
            "raw_replace_all_allowed": False,
        },
    )
    preexisting_ids = plugin_prestate["preexisting_plugin_ids"]
    guard = {
        "version": request.version,
        "target_id": target.object,
        "target_type": target_type,
        "target_path": target.row.get("path"),
        "descriptor": descriptor.as_dict(),
        "plan": plan_payload,
        "snapshot": plugin_prestate,
        "property_metadata": property_metadata,
        **({"new_object_default_evidence": default_evidence} if default_evidence else {}),
    }
    verification: dict[str, Any] = {
        "kind": "object-plugin-created",
        "version": request.version,
        "target_id": target.object,
        "target_type": target_type,
        "descriptor": descriptor.as_dict(),
        "placement": dict(plugin_plan.placement),
        "preexisting_plugin_ids": list(preexisting_ids),
        "property_validation": [
            item.as_dict() for item in plugin_plan.validated_properties
        ],
        "readback_fields": list(plugin_verification_fields(descriptor)),
        "readback_view": {
            "language": descriptor.language,
            "platform": descriptor.platform,
        },
    }
    if default_evidence:
        verification["new_object_default_evidence"] = default_evidence
    if "name_binding" in plugin_plan.verification:
        verification["name_binding"] = dict(plugin_plan.verification["name_binding"])
    if plugin_prestate["kind"] in {"metadata_slots", "metadata_members"}:
        verification["metadata_snapshot"] = plugin_prestate
        if plugin_prestate["kind"] == "metadata_members":
            from .metadata_plugin_placement import DIRECT_METADATA_VERIFICATION
            verification["verification_scope"] = dict(DIRECT_METADATA_VERIFICATION)
    if plugin_prestate["kind"] == "shareset_children":
        verification["preexisting_children"] = list(plugin_prestate["rows"])
    if plugin_prestate["kind"] == "fixed_effect_references":
        verification["pre_effect_references"] = dict(
            plugin_prestate["fixed_effects"]
        )
    elif plugin_prestate["kind"] == "effect_slots":
        verification["preexisting_effect_slot_ids"] = [
            str(row["id"])
            for row in plugin_prestate["effect_slots"]
        ]
    cleanup = {
        "kind": "delete-created-plugin-after-fresh-preview",
        "description": (
            "Cleanup may delete only the verified returned plug-in GUID after "
            "a separate fresh destructive preview."
        ),
        "automatic": False,
        "automatic_retry": False,
        "source": "verification_result.plugin.id",
    }
    return (
        preview,
        {"target": target, **reference_roles},
        {"plugin_creation_guard": guard, **({"reference_target_conditions": reference_conditions} if reference_conditions else {})},
        verification,
        cleanup,
    )


def guard(*, operation, prepared, pre_state, read_call, readbacks, assertions):
    plugin_guard = (
        pre_state.get("plugin_creation_guard")
        if isinstance(pre_state, Mapping)
        else None
    )
    if isinstance(plugin_guard, Mapping):
        request_payload = prepared.get("request")
        version = (
            request_payload.get("version")
            if isinstance(request_payload, Mapping)
            else None
        )
        target_id = plugin_guard.get("target_id")
        target_type = plugin_guard.get("target_type")
        raw_descriptor = plugin_guard.get("descriptor")
        expected_snapshot = plugin_guard.get("snapshot")
        expected_metadata = plugin_guard.get("property_metadata")
        expected_plan = plugin_guard.get("plan")
        if (
            operation != "object.createPlugin"
            or not isinstance(version, str)
            or not isinstance(target_id, str)
            or not _PLUGIN_GUID.fullmatch(target_id)
            or not isinstance(target_type, str)
            or not isinstance(raw_descriptor, Mapping)
            or not isinstance(expected_snapshot, Mapping)
            or not isinstance(expected_metadata, list)
            or not isinstance(expected_plan, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin execution guard is malformed.",
            )
        try:
            descriptor = normalize_plugin_creation(raw_descriptor)
        except PluginOperationContractError as exc:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin descriptor in the immutable preview is malformed.",
                details=exc.as_dict(),
            ) from exc

        def plugin_guard_read(
            uri: str,
            args: Mapping[str, Any],
            options: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            result = read_call(uri, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    f"{uri} plug-in execution guard readback must be an object.",
                )
            normalized = dict(result)
            readbacks.append(
                {
                    "role": "plugin-creation-guard",
                    "uri": uri,
                    "args": dict(args),
                    "options": dict(options),
                    "result": normalized,
                }
            )
            return normalized

        actual_metadata: list[dict[str, Any]] = []
        for metadata_request in plugin_property_metadata_requests(descriptor):
            info = _read_property_info(
                plugin_guard_read,
                class_id=descriptor.class_id,
                name=str(metadata_request["args"]["property"]),
            )
            actual_metadata.append(info.as_dict())
        actual_snapshot = _read_plugin_prestate(
            version=version,
            target_id=target_id,
            descriptor=descriptor,
            read=plugin_guard_read,
            target_type=target_type,
        )
        assertions.extend(
            [
                {
                    "name": "plug-in classId-scoped property metadata is unchanged",
                    "passed": actual_metadata == expected_metadata,
                    "evidence": {
                        "expected": expected_metadata,
                        "actual": actual_metadata,
                    },
                },
                {
                    "name": "complete plug-in placement pre-state is unchanged",
                    "passed": actual_snapshot == expected_snapshot,
                    "evidence": {
                        "expected": expected_snapshot,
                        "actual": actual_snapshot,
                    },
                },
            ]
        )
        fixed_effects = (
            actual_snapshot.get("fixed_effects")
            if actual_snapshot.get("kind") == "fixed_effect_references"
            else None
        )
        try:
            actual_plan = build_plugin_creation_plan(
                version=version,
                target_id=target_id,
                target_type=target_type,
                target_path=plugin_guard.get("target_path"),
                request=descriptor,
                property_metadata=actual_metadata or None,
                effect_slots_2022=(
                    fixed_effects
                    if isinstance(fixed_effects, Mapping)
                    else None
                ),
            ).as_dict()
        except PluginOperationContractError as exc:
            assertions.append(
                {
                    "name": "closed plug-in creation plan can be replayed",
                    "passed": False,
                    "evidence": exc.as_dict(),
                }
            )
        else:
            prepared_dispatch = prepared.get("dispatch")
            expected_dispatch = actual_plan.get("dispatch")
            assertions.extend(
                [
                    {
                        "name": "closed plug-in creation plan is unchanged",
                        "passed": actual_plan == expected_plan,
                        "evidence": {
                            "expected": expected_plan,
                            "actual": actual_plan,
                        },
                    },
                    {
                        "name": "closed plug-in dispatch still matches the replayed plan",
                        "passed": (
                            isinstance(prepared_dispatch, Mapping)
                            and isinstance(expected_dispatch, Mapping)
                            and dict(prepared_dispatch) == dict(expected_dispatch)
                        ),
                        "evidence": {
                            "expected": expected_dispatch,
                            "actual": prepared_dispatch,
                        },
                    },
                ]
            )


def verify(*, operation, plan, execution_result, check, check_result_schema, read_object, read_direct_children, read_call, assertions, readbacks):
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    version = plan.get("version")
    target_id = plan.get("target_id")
    target_type = plan.get("target_type")
    raw_descriptor = plan.get("descriptor")
    placement = plan.get("placement")
    preexisting_ids = plan.get("preexisting_plugin_ids")
    raw_property_validation = plan.get("property_validation")
    raw_readback_fields = plan.get("readback_fields")
    raw_readback_view = plan.get("readback_view")
    if (
        version not in SUPPORTED_PLUGIN_VERSIONS
        or not isinstance(target_id, str)
        or not _PLUGIN_GUID.fullmatch(target_id)
        or not isinstance(target_type, str)
        or not target_type
        or not isinstance(raw_descriptor, Mapping)
        or not isinstance(placement, Mapping)
        or not isinstance(preexisting_ids, list)
        or not all(
            isinstance(value, str) and _PLUGIN_GUID.fullmatch(value)
            for value in preexisting_ids
        )
        or len({value.casefold() for value in preexisting_ids})
        != len(preexisting_ids)
        or not isinstance(raw_readback_fields, list)
        or not isinstance(raw_readback_view, Mapping)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin verification plan is malformed.",
        )
    try:
        descriptor = normalize_plugin_creation(raw_descriptor)
    except PluginOperationContractError as exc:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin verification descriptor is malformed.",
            details=exc.as_dict(),
        ) from exc

    expected_readback_fields = list(plugin_verification_fields(descriptor))
    if raw_readback_fields != expected_readback_fields:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin verification fields do not match the "
            "immutable descriptor.",
            details={
                "expected": expected_readback_fields,
                "actual": raw_readback_fields,
            },
        )
    if (
        set(raw_readback_view) != {"language", "platform"}
        or raw_readback_view.get("language") != descriptor.language
        or raw_readback_view.get("platform") != descriptor.platform
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin verification language/platform view does "
            "not match the immutable descriptor.",
            details={
                "expected": {
                    "language": descriptor.language,
                    "platform": descriptor.platform,
                },
                "actual": dict(raw_readback_view),
            },
        )
    validated_properties = _sealed_plugin_property_validation(
        raw_property_validation,
        descriptor=descriptor,
    )

    base_plan_fields = {
        "kind",
        "version",
        "target_id",
        "target_type",
        "descriptor",
        "placement",
        "preexisting_plugin_ids",
        "property_validation",
        "readback_fields",
        "readback_view",
    }
    expected_name_policy = plugin_name_policy(descriptor, version=version)
    if "space_substitution" in expected_name_policy:
        base_plan_fields.add("name_binding")
        if plan.get("name_binding") != expected_name_policy:
            raise OperationContractError("INVALID_PREVIEW", "Plug-in name acceptance must match the immutable version and placement.")
    default_evidence = plan.get("new_object_default_evidence", [])
    if default_evidence:
        base_plan_fields.add("new_object_default_evidence")
    if descriptor.kind == "source" or descriptor.placement == "shareset":
        expected_plan_fields = base_plan_fields | ({"preexisting_children"} if descriptor.placement == "shareset" else set())
        expected_placement_kind = f"{descriptor.kind}_shareset_child" if descriptor.placement == "shareset" else "source_child"
        placement_shape_matches = (
            placement.get("collection") == "children"
        )
    elif descriptor.kind == "metadata":
        expected_plan_fields = base_plan_fields | {"metadata_snapshot"}
        expected_placement_kind = "metadata_slot_append" if version == "2025.1" else "metadata_list_append"
        placement_shape_matches = placement.get("collection") == "@Metadata"
        if version != "2025.1":
            from .metadata_plugin_placement import DIRECT_METADATA_VERIFICATION
            expected_plan_fields.add("verification_scope")
            if plan.get("verification_scope") != DIRECT_METADATA_VERIFICATION:
                raise OperationContractError("INVALID_PREVIEW", "Direct Metadata must disclose its exact observed ownership scope.")
            verification_strength = "direct_metadata_list_and_plugin_fields"
            business_state_verified = False
            success_status = "result_schema_checked"
    elif version == "2022.1":
        expected_plan_fields = base_plan_fields | {
            "pre_effect_references"
        }
        expected_placement_kind = "fixed_effect_reference"
        selected_effect_field = placement.get("effect_slot")
        placement_shape_matches = (
            selected_effect_field in WWISE_2022_EFFECT_FIELDS
            and placement.get("collection") == selected_effect_field
        )
    else:
        expected_plan_fields = base_plan_fields | {
            "preexisting_effect_slot_ids"
        }
        expected_placement_kind = "effect_slot_append"
        placement_shape_matches = (
            placement.get("collection") == "@Effects"
        )
    if (
        set(plan) != expected_plan_fields
        or placement.get("kind") != expected_placement_kind
        or not placement_shape_matches
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "object.createPlugin verification placement is malformed for "
            "the immutable version and plug-in kind.",
            details={
                "version": version,
                "plugin_kind": descriptor.kind,
                "placement": dict(placement),
                "missing_plan_fields": sorted(
                    expected_plan_fields - set(plan)
                ),
                "unknown_plan_fields": sorted(
                    set(plan) - expected_plan_fields
                ),
            },
        )

    pre_effect_references: Mapping[str, Any] | None = None
    preexisting_effect_slot_ids: list[str] | None = None
    if expected_placement_kind == "fixed_effect_reference":
        raw_pre_effect_references = plan.get("pre_effect_references")
        if (
            not isinstance(raw_pre_effect_references, Mapping)
            or set(raw_pre_effect_references)
            != set(WWISE_2022_EFFECT_FIELDS)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin fixed Effect pre-state is malformed.",
            )
        pre_effect_references = dict(raw_pre_effect_references)
    elif expected_placement_kind == "effect_slot_append":
        raw_preexisting_slot_ids = plan.get(
            "preexisting_effect_slot_ids"
        )
        if (
            not isinstance(raw_preexisting_slot_ids, list)
            or not all(
                isinstance(value, str)
                and _PLUGIN_GUID.fullmatch(value)
                for value in raw_preexisting_slot_ids
            )
            or len(
                {
                    value.casefold()
                    for value in raw_preexisting_slot_ids
                }
            )
            != len(raw_preexisting_slot_ids)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.createPlugin EffectSlot pre-state is malformed.",
            )
        preexisting_effect_slot_ids = list(
            raw_preexisting_slot_ids
        )

    readback_view = {
        "fields": list(raw_readback_fields),
        "language": raw_readback_view.get("language"),
        "platform": raw_readback_view.get("platform"),
    }
    check_result_schema(OBJECT_SET_URI, version)
    try:
        result_binding = _extract_plugin_result_binding(
            _execution_payload(execution_result),
            target_id=target_id,
            descriptor=descriptor,
            placement=placement,
            version=version,
        )
    except OperationContractError as exc:
        check(
            "object.set returned exactly one plug-in placement binding",
            False,
            exc.as_dict(),
        )
        return _verification(operation, assertions, readbacks)
    check(
        "object.set returned exactly one plug-in placement binding",
        True,
        result_binding,
    )

    created_id = result_binding["created_id"]
    if descriptor.placement == "shareset":
        # Native success and the new object's readback cannot establish
        # preservation of the independent Work Unit children.
        before = plan.get("preexisting_children")
        if not isinstance(before, list) or not all(isinstance(row, Mapping) for row in before):
            raise OperationContractError("INVALID_PREVIEW", "ShareSet preservation pre-state is malformed.")
        after_rows = read_direct_children(object_id=target_id, fields=("id", "name", "type", "parent"))
        try:
            after = []
            for row in after_rows:
                child_id = _plugin_guid(row.get("id"), field="shareset_child.id")
                parent_id = _plugin_guid(row.get("parent"), field="shareset_child.parent")
                if not _same_identity(parent_id, target_id) or not isinstance(row.get("name"), str) or not isinstance(row.get("type"), str):
                    raise OperationContractError("INVALID_READBACK", "ShareSet child ownership is malformed.")
                after.append({"id": child_id, "name": row["name"], "type": row["type"], "parent": parent_id})
            created_rows = [row for row in after if _same_identity(row["id"], created_id)]
            if len(created_rows) != 1:
                raise OperationContractError("INVALID_READBACK", "Created ShareSet must occur exactly once in its complete parent roster.")
            actual_name = created_rows[0]["name"]
            try:
                bind_plugin_name(descriptor, version=version, actual_name=actual_name)
            except PluginOperationContractError as exc:
                raise OperationContractError("PLUGIN_READBACK_MISMATCH", str(exc), details=exc.as_dict()) from exc
            if result_binding["created"].get("name", actual_name) != actual_name:
                raise OperationContractError("PLUGIN_READBACK_MISMATCH", "Returned and independently observed ShareSet names disagree.")
            result_binding["observed_name"] = actual_name
            expected = [dict(row) for row in before] + [{"id": created_id, "name": actual_name, "type": descriptor.object_type, "parent": target_id}]
            order = lambda row: row["id"].casefold()
            preserved = sorted(after, key=order) == sorted(expected, key=order)
        except OperationContractError as exc:
            check("ShareSet creation preserves every unrelated child", False, exc.as_dict())
        else:
            check("ShareSet creation preserves every unrelated child", preserved, {"expected": expected, "actual": after})
    expected_parent_id = target_id
    if expected_placement_kind == "source_child" or descriptor.placement == "shareset":
        plugin_id = created_id
        placement_evidence: dict[str, Any] = {
            "kind": expected_placement_kind
        }
    elif expected_placement_kind == "metadata_list_append":
        from .metadata_plugin_placement import appended_direct_metadata_binding, observe_metadata_placement
        try:
            def metadata_read(uri, args, options):
                result = read_call(uri, args, options)
                readbacks.append({"role": "direct-metadata-placement", "uri": uri,
                    "args": dict(args), "options": dict(options), "result": result})
                return result
            after = observe_metadata_placement(version, target_id, target_type, read=metadata_read)
            plugin_id = appended_direct_metadata_binding(plan["metadata_snapshot"], after, created_id)
        except (OperationContractError, ValueError, KeyError, TypeError) as exc:
            check("direct Metadata appends its exact new member and preserves prior order/state", False,
                exc.as_dict() if isinstance(exc, OperationContractError) else {"error": str(exc)})
            return _verification(operation, assertions, readbacks)
        check("direct Metadata appends its exact new member and preserves prior order/state", True,
            {"before": plan["metadata_snapshot"], "after": after})
        placement_evidence = {"kind": "metadata_list_append", "target_id": target_id}
    elif expected_placement_kind == "metadata_slot_append":
        from .metadata_plugin_placement import appended_metadata_binding, observe_metadata_placement
        try:
            before = plan["metadata_snapshot"]
            def metadata_read(uri, args, options):
                result = read_call(uri, args, options)
                readbacks.append({"role": "custom-metadata-placement", "uri": uri,
                    "args": dict(args), "options": dict(options), "result": result})
                return result
            after = observe_metadata_placement(version, target_id, target_type, read=metadata_read)
            plugin_id = appended_metadata_binding(before, after, created_id, result_binding["created"])
        except (OperationContractError, ValueError, KeyError, TypeError) as exc:
            check("custom Metadata appends one source-owned slot and preserves prior ordered membership/references", False,
                exc.as_dict() if isinstance(exc, OperationContractError) else {"error": str(exc)})
            return _verification(operation, assertions, readbacks)
        check("custom Metadata appends one source-owned slot and preserves prior ordered membership/references", True,
            {"before": before, "after": after})
        expected_parent_id = created_id
        placement_evidence = {"kind": "metadata_slot_append", "slot_id": created_id, "target_id": target_id}
    elif expected_placement_kind == "fixed_effect_reference":
        target_rows = read_object(
            object_id=target_id,
            fields=PLUGIN_2022_EFFECT_TARGET_READBACK_FIELDS,
        )
        check(
            "Wwise 2022.1 Effect target GUID resolves exactly once",
            len(target_rows) == 1,
            target_rows,
        )
        if len(target_rows) != 1:
            return _verification(
                operation,
                assertions,
                readbacks,
            )
        plugin_id = created_id
        placement_evidence = {
            "kind": "fixed_effect_reference",
            "selected_effect_field": placement["effect_slot"],
            "pre_effect_references": dict(
                pre_effect_references or {}
            ),
            "target_post_readback": target_rows[0],
        }
    else:
        slot_id = created_id
        slot_rows = read_object(
            object_id=slot_id,
            fields=PLUGIN_EFFECT_SLOT_READBACK_FIELDS,
        )
        check(
            "created EffectSlot GUID resolves exactly once",
            len(slot_rows) == 1,
            slot_rows,
        )
        if len(slot_rows) != 1:
            return _verification(operation, assertions, readbacks)
        slot = slot_rows[0]
        try:
            plugin_id = _plugin_guid(
                slot.get("@Effect"),
                field="created_effect_slot.@Effect",
            )
        except OperationContractError as exc:
            check(
                "created EffectSlot exposes one canonical @Effect binding",
                False,
                exc.as_dict(),
            )
            return _verification(operation, assertions, readbacks)
        check(
            "created EffectSlot exposes one canonical @Effect binding",
            True,
            {"effect_slot_id": slot_id, "plugin_id": plugin_id},
        )
        expected_parent_id = slot_id
        placement_evidence = {
            "kind": "effect_slot_append",
            "preexisting_effect_slot_ids": list(
                preexisting_effect_slot_ids or []
            ),
            "created_effect_slot": slot,
        }

    plugin_rows = read_object(
        object_id=plugin_id,
        fields=raw_readback_fields,
        language=descriptor.language,
        platform=descriptor.platform,
    )
    check(
        "created plug-in GUID resolves exactly once",
        len(plugin_rows) == 1,
        plugin_rows,
    )
    if len(plugin_rows) != 1:
        return _verification(operation, assertions, readbacks)
    actual_plugin_id = plugin_rows[0].get("id")
    exact_plugin_id = (isinstance(actual_plugin_id, str)
        and _PLUGIN_GUID.fullmatch(actual_plugin_id) is not None
        and _same_identity(actual_plugin_id, plugin_id))
    check("created plug-in exact readback retains its resolved GUID", exact_plugin_id,
          {"expected_id": plugin_id, "actual_id": actual_plugin_id})
    if not exact_plugin_id:
        return _verification(operation, assertions, readbacks)
    bound_name = result_binding.get("observed_name", result_binding["created"].get("name"))
    if descriptor.placement == "shareset":
        check("created ShareSet name agrees across native result and independent reads",
              bound_name is not None and plugin_rows[0].get("name") == bound_name,
              {"returned_name": result_binding["created"].get("name"), "roster_name": result_binding.get("observed_name"),
               "readback_name": plugin_rows[0].get("name")})
    if default_evidence:
        fields = _dedupe_fields(["id", *("@" + requirement["name"]
            for item in default_evidence for requirement in item["requirements"])])
        condition_rows = read_object(object_id=plugin_id, fields=fields,
                                     language=descriptor.language, platform=descriptor.platform)
        exact = len(condition_rows) == 1 and _same_identity(condition_rows[0].get("id"), plugin_id)
        for item in default_evidence:
            for requirement in item["requirements"]:
                name = requirement["name"]
                row = condition_rows[0] if exact else {}
                expected = requirement["effective_value"]
                passed = (_reference_requirement_matches(row, name, expected)
                          if requirement["kind"] == "reference" else
                          _has_field(row, name) and condition_values_equal(_field_value(row, name), expected))
                check(f"created plug-in prerequisite {name} is independently verified", exact and passed,
                      {"expected": expected, "rows": condition_rows})
    try:
        evidence = verify_created_plugin_row(
            descriptor,
            plugin_rows[0],
            version=version,
            expected_parent_id=expected_parent_id,
            expected_owner_id=target_id,
            validated_properties=validated_properties,
            preexisting_plugin_ids=preexisting_ids,
            readback_view=readback_view,
            placement_evidence=placement_evidence,
        )
    except PluginOperationContractError as exc:
        check(
            "created plug-in requested state and placement match the immutable plan",
            False,
            exc.as_dict(),
        )
    else:
        check(
            "created plug-in requested state and placement match the immutable plan",
            True,
            evidence.as_dict(),
        )
    outcome = _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope"),
    )
    if plan.get("verification_scope", {}).get("mode") == "direct_metadata_list_association_and_fields":
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            "The new Metadata GUID/class/fields and ordered direct List association were checked; intrinsic owner/parent values are observations, not proof of local ownership. Do not replay the executed constructor.",
            outcome.verification_strength, False, plan["verification_scope"])
    return outcome
