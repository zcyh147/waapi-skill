"""Validate metadata and materialize import fields from ordinary or table declarations."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .builders.identity import ResolvedObject
from .builders.metadata import PropertyInfoMetadataRecord
from .canonical import canonical_json_bytes
from .operation_contracts import OperationContractError, OperationRequest, ReadCall
from .operation_field_dependencies import _apply_reference_activation_dependencies
from .operation_field_metadata import (
    _metadata_is_reference,
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
)
from .operation_identity import _resolve_identity
from .operation_import import MAX_NATIVE_AUDIO_IMPORT_ROWS
from .operation_import_originals import _localized_import_read_language
from .operation_import_sources import (
    _import_requires_explicit_source,
    _is_explicit_import_source_target,
)
from .operation_object_reads import (
    _object_type_token,
    _read_object_type_catalog,
    _resolve_import_audio_source_class,
    _resolve_object_type,
    _valid_object_id,
)
from .operation_reference_targets import _require_reference_target_allowed


def _prepare_import_dynamic_fields(
    request: OperationRequest,
    *,
    source_operation: str,
    raw_targets: Sequence[Mapping[str, Any]],
    dispatch_args: Mapping[str, Any],
    read: ReadCall,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, ResolvedObject]]:
    """Validate and materialize native ``@Property`` import fields.

    The public request never contains a raw ``@`` key.  Property/reference
    tokens are checked against live class-scoped metadata, references are
    resolved to canonical IDs, and only then are the trusted WAAPI keys added
    to ``audio.import`` rows.  Tab-delimited files already contain their wire
    columns, so this path validates and seals their typed readback oracle
    without rewriting the proven input file.
    """

    if source_operation not in {"audio.import", "audio.importTabDelimited"}:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Unknown closed import operation for dynamic-field validation.",
        )
    targets = [dict(row) for row in raw_targets]
    # The packaged catalog is discovery evidence, not mutation authority.
    # Resolve the class id from the connected Wwise instance.  The gateway
    # wraps this exact read with the session-bound metadata cache, so repeated
    # previews avoid another WAAPI round trip without accepting stale
    # cross-build or plug-in-specific type metadata.
    type_catalog = _read_object_type_catalog(read)
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ] = {}
    identity_cache: dict[bytes, ResolvedObject] = {}
    roles: dict[str, ResolvedObject] = {}

    raw_dispatch_rows = dispatch_args.get("imports")
    if source_operation == "audio.import":
        if (
            not isinstance(raw_dispatch_rows, list)
            or len(raw_dispatch_rows) != len(targets)
            or not all(isinstance(row, Mapping) for row in raw_dispatch_rows)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "audio.import dynamic fields require one dispatch row per target.",
            )
        dispatch_rows = [dict(row) for row in raw_dispatch_rows]
    else:
        dispatch_rows = []

    def property_info(class_id: int, name: str) -> PropertyInfoMetadataRecord:
        return _read_property_info_cached(
            read,
            cache=property_info_cache,
            class_id=class_id,
            name=name,
        )

    def resolve_reference(identity: Mapping[str, Any], *, role: str) -> ResolvedObject:
        try:
            cache_key = canonical_json_bytes(dict(identity))
        except (TypeError, ValueError) as exc:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} identity is not canonical JSON.",
            ) from exc
        cached = identity_cache.get(cache_key)
        if cached is None:
            cached = _resolve_identity(
                identity,
                role=role,
                read=read,
                identity_cache=identity_cache,
            )
            identity_cache[cache_key] = cached
        roles[role] = cached
        return cached

    for index, target in enumerate(targets):
        requested_type = target.get("requested_object_type", "Sound")
        if not isinstance(requested_type, str):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An import target has a malformed requested object type.",
                details={"index": index, "requested_type": requested_type},
            )
        metadata_type = _import_metadata_object_type(
            requested_type,
            version=request.version,
        )
        type_info = _resolve_object_type(metadata_type, catalog=type_catalog)
        if (
            request.version == "2025.1"
            and _object_type_token(requested_type) == "actormixer"
            and _object_type_token(type_info.name) != "propertycontainer"
        ):
            raise OperationContractError(
                "INVALID_OBJECT_TYPE",
                "Wwise 2025.1 ActorMixer imports must resolve through the live PropertyContainer metadata row.",
                details={
                    "requested": requested_type,
                    "resolved": type_info.as_dict(),
                },
            )
        target["metadata_object_type"] = type_info.name
        target["metadata_class_id"] = type_info.class_id
        target["class_metadata"] = [type_info.as_dict()]
        if _is_explicit_import_source_target(target, source_operation):
            owner_type = _resolve_object_type("Sound", catalog=type_catalog)
            target["source_owner_class_id"] = owner_type.class_id
            target["class_metadata"].append(owner_type.as_dict())
        if target.get("media_expected") is True or target.get("localized_owner_only") is True:
            source_type = _resolve_import_audio_source_class(request.version, catalog=type_catalog)
            target["audio_source_class_id"] = source_type.class_id
            target["class_metadata"].append(source_type.as_dict())

        raw_properties = target.get("requested_properties", [])
        raw_references = target.get("requested_references", [])
        raw_dynamic = target.get("requested_dynamic_fields", [])
        if not isinstance(raw_properties, list) or not all(
            isinstance(item, Mapping) for item in raw_properties
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Import property descriptors are malformed.",
                details={"index": index},
            )
        if not isinstance(raw_references, list) or not all(
            isinstance(item, Mapping) for item in raw_references
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Import reference descriptors are malformed.",
                details={"index": index},
            )
        if not isinstance(raw_dynamic, list) or not all(
            isinstance(item, Mapping) for item in raw_dynamic
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Tab-delimited dynamic-field descriptors are malformed.",
                details={"index": index},
            )

        property_requests: list[dict[str, Any]] = [
            {"name": item.get("name"), "value": item.get("value"), "source": "request"}
            for item in raw_properties
        ]
        reference_requests: list[dict[str, Any]] = [
            {"name": item.get("name"), "target": item.get("target"), "source": "request"}
            for item in raw_references
        ]
        for dynamic_index, item in enumerate(raw_dynamic):
            name = item.get("name")
            kind = item.get("kind")
            value = item.get("value")
            if (
                not isinstance(name, str)
                or kind not in {"property", "reference", "auto"}
                or not isinstance(value, str)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A tab-delimited dynamic field lacks a closed name, kind, or value.",
                    details={"index": index, "dynamic_index": dynamic_index},
                )
            info = property_info(type_info.class_id, name)
            is_reference = _metadata_is_reference(info)
            if kind == "property" and is_reference:
                raise OperationContractError(
                    "INVALID_PROPERTY",
                    "A Property[...] column resolves to live reference metadata.",
                    details={"index": index, "name": name},
                )
            if kind == "reference" and not is_reference:
                raise OperationContractError(
                    "INVALID_REFERENCE",
                    "A Reference[...] column resolves to live property metadata.",
                    details={"index": index, "name": name},
                )
            if is_reference:
                reference_requests.append(
                    {
                        "name": name,
                        "target": _tab_import_reference_identity(
                            value,
                            field=f"targets[{index}].dynamic[{dynamic_index}]",
                        ),
                        "source": "tab",
                    }
                )
            else:
                _require_tab_import_property_admission(
                    version=request.version,
                    metadata_type=type_info.name,
                    metadata_class_id=type_info.class_id,
                    info=info,
                    row_number=target.get("row_number"),
                    header=item.get("header"),
                )
                property_requests.append(
                    {
                        "name": name,
                        "value": _coerce_tab_import_property_value(
                            info,
                            value,
                            field=f"targets[{index}].dynamic[{dynamic_index}]",
                        ),
                        "source": "tab",
                    }
                )

        property_specs: list[dict[str, Any]] = []
        property_info_by_name: dict[str, PropertyInfoMetadataRecord] = {}
        seen_fields: set[str] = set()
        for property_index, descriptor in enumerate(property_requests):
            name = descriptor.get("name")
            if not isinstance(name, str) or not name:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An import property descriptor lacks a name.",
                    details={"index": index, "property_index": property_index},
                )
            key = name.casefold()
            if key in seen_fields:
                raise OperationContractError(
                    "DUPLICATE_FIELD",
                    "An import target assigns one property/reference more than once.",
                    details={"index": index, "name": name},
                )
            seen_fields.add(key)
            info = property_info(type_info.class_id, name)
            _require_object_property_value(info, descriptor.get("value"))
            property_info_by_name[key] = info
            property_specs.append(
                {
                    "name": info.name,
                    "value": descriptor.get("value"),
                    "metadata_type": info.type,
                    "source": descriptor.get("source"),
                }
            )

        from .effect_render_conditions import legacy_import_owner
        legacy_render = legacy_import_owner(version=request.version, class_id=type_info.class_id, properties=property_specs)
        if legacy_render:
            target["legacy_effect_render"] = True
        reference_specs: list[dict[str, Any]] = []
        derived_properties: dict[str, Any] = {}
        for reference_index, descriptor in enumerate(reference_requests):
            name = descriptor.get("name")
            identity = descriptor.get("target")
            if not isinstance(name, str) or not name or not isinstance(identity, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An import reference descriptor lacks a name or closed identity.",
                    details={"index": index, "reference_index": reference_index},
                )
            key = name.casefold()
            if key in seen_fields:
                raise OperationContractError(
                    "DUPLICATE_FIELD",
                    "An import target assigns one property/reference more than once.",
                    details={"index": index, "name": name},
                )
            seen_fields.add(key)
            info = property_info(type_info.class_id, name)
            _require_object_reference_metadata(info)
            activation_properties = () if legacy_render else _apply_reference_activation_dependencies(
                info,
                read=read,
                class_id=type_info.class_id,
                property_specs=property_specs,
                property_info_by_name=property_info_by_name,
                derived_properties=derived_properties,
                request_path=f"targets[{index}].references[{reference_index}]",
                property_info_cache=property_info_cache,
            )
            resolved = resolve_reference(
                identity,
                role=f"targets[{index}].references[{reference_index}].target",
            )
            _require_reference_target_allowed(info, resolved)
            reference_spec: dict[str, Any] = {
                "name": info.name,
                "target_id": resolved.object,
                "source": descriptor.get("source"),
            }
            if activation_properties:
                reference_spec["activation_properties"] = list(
                    activation_properties
                )
            reference_specs.append(reference_spec)

        if source_operation == "audio.importTabDelimited":
            explicitly_supplied = {
                str(item.get("name")).casefold()
                for item in property_requests
                if isinstance(item.get("name"), str)
            }
            missing_activation_columns = sorted(
                name
                for name in derived_properties
                if name.casefold() not in explicitly_supplied
            )
            if (missing_activation_columns and target.get("localized_owner_only") is True
                    and dispatch_args.get("importOperation") == "useExisting"):
                # The exact existing owner is resolved below. An unchanged TSV
                # may omit activators only when its live state already satisfies
                # them; validated_properties retains their prewrite/verify guard.
                target["required_existing_activation"] = missing_activation_columns
            elif missing_activation_columns:
                raise OperationContractError(
                    "TAB_REFERENCE_DEPENDENCY_REQUIRES_COLUMN",
                    "A tab-delimited reference requires explicit Boolean activation property columns.",
                    details={
                        "index": index,
                        "missing_properties": missing_activation_columns,
                    },
                )

        if ((source_operation == "audio.import" or target.get("localized_owner_fields") is True)
                and _localized_import_read_language(target.get("requested_language")) is not None
                and (property_specs or reference_specs)):
            target["localized_owner_field_metadata"] = [
                property_info(type_info.class_id, name).as_dict()
                for name in sorted({spec["name"] for spec in [*property_specs, *reference_specs]})
            ]
        if property_specs:
            target["validated_properties"] = property_specs
        if reference_specs:
            target["validated_references"] = reference_specs
        targets[index] = target

    trusted_dispatch = dict(dispatch_args)
    if source_operation == "audio.import":
        trusted_dispatch["imports"] = dispatch_rows
    return targets, trusted_dispatch, roles


def _materialize_audio_import_dynamic_rows(
    *,
    dispatch_args: Mapping[str, Any],
    targets: Sequence[Mapping[str, Any]],
    version: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Materialize Sound/MusicTrack fields onto their native owner.

    A native import row whose final object is an implicitly created
    ``AudioFileSource`` applies ``@Property`` and ``@Reference`` fields to that
    source, not to the requested Sound/Track. The public contract remains one
    logical row per target. Internally, a media row with dynamic object fields
    is therefore expanded into an ordered structure row followed by an
    explicit ``AudioFileSource`` media row, while the WAAPI call count remains
    exactly one. MusicTrack media always uses an explicit source: importing
    onto an already-created Track path alone can silently create no media.
    Bound Switch and Dialogue associations also belong on that owner row, including when
    reuse targets a Source GUID and no property/reference/Event was requested.
    Events on an exact existing source binding likewise require a separate
    owner row: an AudioFileSource cannot be the Event Action's Sound target.
    Localized Audio Source notes also use the explicit Source row so their
    native notes field is bound to the requested Source rather than its owner.
    """

    raw_rows = dispatch_args.get("imports")
    if (
        not isinstance(raw_rows, list)
        or len(raw_rows) != len(targets)
        or not all(isinstance(row, Mapping) for row in raw_rows)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio.import rows must remain bound one-to-one to logical targets before native materialization.",
        )

    target_paths = {
        str(target.get("canonical_target_path")).casefold()
        for target in targets
        if isinstance(target.get("canonical_target_path"), str)
    }
    claimed_source_paths: set[str] = set()
    native_rows: list[dict[str, Any]] = []
    mapping: list[dict[str, Any]] = []

    for index, (raw_row, raw_target) in enumerate(
        zip(raw_rows, targets, strict=True)
    ):
        row = dict(raw_row)
        target = dict(raw_target)
        properties = target.get("validated_properties", [])
        references = target.get("validated_references", [])
        if not isinstance(properties, list) or not all(
            isinstance(item, Mapping) for item in properties
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Validated audio.import properties are malformed.",
                details={"index": index},
            )
        if not isinstance(references, list) or not all(
            isinstance(item, Mapping) for item in references
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Validated audio.import references are malformed.",
                details={"index": index},
            )

        dynamic_fields: dict[str, Any] = {}
        for spec in properties:
            name = spec.get("name")
            if not isinstance(name, str) or not name:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A validated audio.import property lacks its canonical name.",
                    details={"index": index, "property": dict(spec)},
                )
            dynamic_fields[f"@{name}"] = spec.get("value")
        for spec in references:
            if spec.get("condition_guard"):
                continue
            name = spec.get("name")
            target_id = spec.get("target_id")
            if (
                not isinstance(name, str)
                or not name
                or not _valid_object_id(target_id)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A validated audio.import reference lacks its canonical name or target GUID.",
                    details={"index": index, "reference": dict(spec)},
                )
            dynamic_fields[f"@{name}"] = target_id

        media_expected = target.get("media_expected")
        if type(media_expected) is not bool:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An audio.import target lacks its explicit media expectation.",
                details={"index": index},
            )
        bound_source_id = target.get("localized_audio_file_source_id")
        if not (_valid_object_id(bound_source_id) and row.get("importLocation") == bound_source_id):
            bound_source_id = target.get("existing_sfx_source_id") if version == "2025.1" else None
        source_targeted_owner_fields = bool(
            media_expected and (row.get("event") or _import_requires_explicit_source(target)) and _valid_object_id(bound_source_id)
        )
        if not _import_requires_explicit_source(target) and not source_targeted_owner_fields:
            row.update(dynamic_fields)
            native_index = len(native_rows)
            native_rows.append(row)
            mapping.append(
                {
                    "logical_index": index,
                    "native_rows": [
                        {
                            "native_index": native_index,
                            "kind": "single",
                            "object_path": row.get("objectPath"),
                        }
                    ],
                }
            )
            continue

        metadata_type = target.get("metadata_object_type")
        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        if _object_type_token(metadata_type) not in {"sound", "musictrack"}:
            raise OperationContractError(
                "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                "Media fields require a live-validated Sound or MusicTrack target.",
                details={
                    "index": index,
                    "metadata_object_type": metadata_type,
                },
            )
        if not isinstance(expected_source_path, str):
            raise OperationContractError(
                "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                "This media type has no sealed AudioFileSource topology for object fields.",
                details={"index": index, "target": target.get("canonical_target_path")},
            )
        source_key = expected_source_path.casefold()
        if source_key in target_paths or source_key in claimed_source_paths:
            raise OperationContractError(
                "DUPLICATE_TARGET",
                "An expanded AudioFileSource path collides with another logical import target.",
                details={"index": index, "source_path": expected_source_path},
            )
        claimed_source_paths.add(source_key)

        object_path = target.get("canonical_target_path") if source_targeted_owner_fields else row.get("objectPath")
        source_name = expected_source_path.rpartition("\\")[2]
        if (
            not isinstance(object_path, str)
            or not object_path
            or object_path.endswith("\\")
            or not source_name
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The logical import row cannot derive one explicit AudioFileSource wire path.",
                details={
                    "index": index,
                    "object_path": object_path,
                    "expected_source_path": expected_source_path,
                },
            )

        supported_fields = {
            "objectPath",
            "importLocation",
            "objectType",
            "audioFile",
            "audioFileBase64",
            "importLanguage",
            "originalsSubFolder",
            "notes",
            "audioSourceNotes",
            "event",
            "dialogueEvent",
            "switchAssignation",
        }
        unexpected_fields = sorted(str(key) for key in set(row) - supported_fields)
        if unexpected_fields:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The logical audio.import row contains fields without a reviewed native owner.",
                details={"index": index, "fields": unexpected_fields},
            )

        structure_row: dict[str, Any] = {
            key: row[key]
            for key in (
                "objectPath",
                "importLocation",
                "objectType",
                "event",
                "dialogueEvent",
                "switchAssignation",
            )
            if key in row
        }
        if source_targeted_owner_fields:
            structure_row["objectPath"] = object_path
            structure_row.pop("importLocation", None)
        if target.get("requested_notes_destination") == "target_object" and "notes" in row:
            structure_row["notes"] = row["notes"]
        structure_row.update(dynamic_fields)

        media_row: dict[str, Any] = {
            "objectPath": f"{object_path}\\<AudioFileSource>{source_name}",
        }
        for key in (
            "importLocation",
            "audioFile",
            "audioFileBase64",
            "importLanguage",
            "originalsSubFolder",
        ):
            if key in row:
                media_row[key] = row[key]
        if source_targeted_owner_fields:
            media_row["objectPath"] = ""
            media_row["importLocation"] = bound_source_id
        if "audioSourceNotes" in row:
            media_row["notes"] = row["audioSourceNotes"]
        elif (
            target.get("requested_notes_destination") == "audio_file_source"
            and "notes" in row
        ):
            media_row["notes"] = row["notes"]
        if ("audioFile" in media_row) == ("audioFileBase64" in media_row):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An expanded AudioFileSource row requires exactly one sealed media input.",
                details={"index": index, "fields": sorted(media_row)},
            )

        structure_index = len(native_rows)
        native_rows.append(structure_row)
        media_index = len(native_rows)
        native_rows.append(media_row)
        mapping.append(
            {
                "logical_index": index,
                "native_rows": [
                    {
                        "native_index": structure_index,
                        "kind": (
                            "music_track_structure"
                            if _object_type_token(metadata_type) == "musictrack"
                            else "sound_structure"
                        ),
                        "object_path": structure_row["objectPath"],
                    },
                    {
                        "native_index": media_index,
                        "kind": "audio_file_source_media",
                        "object_path": media_row["objectPath"],
                        "canonical_result_path": expected_source_path,
                    },
                ],
            }
        )

    if len(native_rows) > MAX_NATIVE_AUDIO_IMPORT_ROWS:
        raise OperationContractError(
            "LIMIT_EXCEEDED",
            "audio.import native row expansion exceeds the closed internal limit.",
            details={
                "logical_rows": len(targets),
                "native_rows": len(native_rows),
                "limit": MAX_NATIVE_AUDIO_IMPORT_ROWS,
            },
        )
    return {**dict(dispatch_args), "imports": native_rows}, mapping


def _import_metadata_object_type(value: str, *, version: str) -> str:
    token = _object_type_token(value)
    if token == "audiofilesource" and version == "2021.1":
        return "AudioSource"
    if token in {"actormixer", "propertycontainer"}:
        # Wwise 2025.1 reflects Actor Mixers as PropertyContainer metadata,
        # while audio.import still accepts the stable native ActorMixer token.
        return "PropertyContainer" if version == "2025.1" else "ActorMixer"
    aliases = {
        "soundsfx": "Sound",
        "soundvoice": "Sound",
        "randomcontainer": "RandomSequenceContainer",
        "sequencecontainer": "RandomSequenceContainer",
        "randomsequencecontainer": "RandomSequenceContainer",
        "actormixer": "ActorMixer",
        "blendcontainer": "BlendContainer",
        "switchcontainer": "SwitchContainer",
        "musicplaylistcontainer": "MusicPlaylistContainer",
        "musicranseqcntr": "MusicPlaylistContainer",
        "musicswitchcontainer": "MusicSwitchContainer",
        "musicsegment": "MusicSegment",
        "musictrack": "MusicTrack",
        "virtualfolder": "Folder",
    }
    return aliases.get(token, value)


def _require_tab_import_property_admission(
    *,
    version: str,
    metadata_type: str,
    metadata_class_id: int,
    info: PropertyInfoMetadataRecord,
    row_number: Any,
    header: Any,
) -> None:
    # The matching 2022.1.19.8584 importTabDelimited refusal establishes this
    # route-specific rule. getPropertyInfo and IsVisible do not certify general
    # writability; this must not restrict ordinary Sound kind construction or
    # claim the same TSV restriction in the other four version lanes.
    if version == "2022.1" and metadata_type == "Sound" and info.name == "IsVoice":
        raise OperationContractError(
            "TAB_PROPERTY_NOT_MODIFIABLE",
            "Wwise 2022.1 does not allow TSV assignment to Sound.IsVoice. "
            "Supply a corrected table using <Sound SFX> with Object Type=Sound SFX "
            "or <Sound Voice> with Object Type=Sound Voice, without the IsVoice assignment.",
            details={
                "version": version,
                "row": row_number,
                "header": header,
                "property": info.name,
                "metadata_object_type": metadata_type,
                "metadata_class_id": metadata_class_id,
                "source_operation": "audio.importTabDelimited",
            },
        )


def _tab_import_reference_identity(value: str, *, field: str) -> Mapping[str, Any]:
    if value.startswith("\\"):
        return {"kind": "path", "value": value}
    if re.fullmatch(r"\{[0-9A-Fa-f-]{36}\}", value):
        return {"kind": "id", "value": value}
    raise OperationContractError(
        "INVALID_IDENTITY",
        f"{field} reference values must be an absolute Wwise path or canonical GUID.",
        details={"value": value},
    )


def _coerce_tab_import_property_value(
    info: PropertyInfoMetadataRecord,
    value: str,
    *,
    field: str,
) -> Any:
    property_type = info.type.casefold()
    try:
        if property_type in {"bool", "boolean"}:
            normalized = value.casefold()
            if normalized not in {"true", "false"}:
                raise ValueError
            result: Any = normalized == "true"
        elif property_type in {
            "int8",
            "int16",
            "int32",
            "int64",
            "uint8",
            "uint16",
            "uint32",
            "uint64",
            "integer",
        }:
            if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value) is None:
                raise ValueError
            result = int(value, 10)
        elif property_type in {"real32", "real64", "float", "double"}:
            result = float(value)
        elif property_type in {"string", "cstring"}:
            result = value
        else:
            raise ValueError
    except (OverflowError, ValueError) as exc:
        raise OperationContractError(
            "INVALID_PROPERTY_VALUE",
            f"{field} cannot be converted using live property metadata.",
            details={
                "property": info.name,
                "metadata_type": info.type,
                "value": value,
            },
        ) from exc
    _require_object_property_value(info, result)
    return result
