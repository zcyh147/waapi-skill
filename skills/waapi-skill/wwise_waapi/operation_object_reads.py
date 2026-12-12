"""Bounded object reads and canonical row checks shared by operation families."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .builders.common import SemanticValidationError
from .builders.identity import OBJECT_GET_URI
from .builders.metadata import ObjectTypeMetadataRecord, parse_get_types_result
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .operation_contracts import OperationContractError, ReadCall
from . import operation_limits
from .operation_object import normalize_object_list_name, ObjectOperationContractError
from .operation_readbacks import (
    identity_key as _identity_key,
    object_rows as _rows,
    same_identity as _same_identity,
)


_PLUGIN_GUID = re.compile(
    r"^\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}$"
)


def _object_type_token(value: Any) -> str:
    return "".join(character for character in str(value).casefold() if character.isalnum())


def _ordinary_object_type_matches(actual: Any, spec: Mapping[str, Any]) -> bool:
    if not isinstance(actual, str) or not actual:
        return False
    token = _object_type_token(actual)
    expected = {_object_type_token(value) for value in (spec.get("requested_type"), spec.get("canonical_type"))
        if isinstance(value, str) and _object_type_token(value)}
    if not token:
        return False
    if expected & {"actormixer", "propertycontainer"}:
        expected.update({"actormixer", "propertycontainer"})
    return token in expected


def _import_object_get_options(
    fields: Sequence[str],
    *,
    language: str | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    options: dict[str, Any] = {"return": list(fields)}
    if language is not None:
        options["language"] = language
    if platform is not None:
        options["platform"] = platform
    return options


def _read_object_path_rows(
    path: str,
    *,
    fields: Sequence[str],
    read: ReadCall,
    language: str | None = None,
    platform: str | None = None,
) -> list[dict[str, Any]]:
    return _rows(
        read(
            OBJECT_GET_URI,
            {"from": {"path": [path]}},
            _import_object_get_options(
                fields,
                language=language,
                platform=platform,
            ),
        )
    )


def _read_object_id_rows(object_id: Any, *, fields: Sequence[str], read: ReadCall, platform: str | None = None) -> list[dict[str, Any]]:
    return _rows(read(OBJECT_GET_URI, {"from": {"id": [object_id]}}, {"return": list(fields), **({"platform": platform} if platform is not None else {})}))


def _bounded_multi_identity_read(
    object_ids: Sequence[Any],
    *,
    fields: Sequence[str],
    read: ReadCall,
    context: str,
    platform: str | None = None,
) -> dict[str, Any]:
    """Read one unique bounded GUID set and classify every returned row."""

    unique_ids: list[Any] = []
    expected_by_key: dict[str, Any] = {}
    for object_id in object_ids:
        key = _identity_key(object_id)
        if key not in expected_by_key:
            expected_by_key[key] = object_id
            unique_ids.append(object_id)
    if not unique_ids:
        return {
            "args": {"from": {"id": []}},
            "options": _import_object_get_options(
                _dedupe_fields(["id", *fields]),
                platform=platform,
            ),
            "result": {"return": []},
            "rows_by_key": {},
            "missing_ids": [],
            "duplicate_ids": [],
            "extra_rows": [],
            "malformed_rows": [],
            "exact": True,
        }
    if len(unique_ids) > MULTI_IDENTITY_READ_MAX_IDS:
        raise OperationContractError(
            "IDENTITY_READ_LIMIT_EXCEEDED",
            f"{context} exceeds the bounded multi-identity read limit.",
            details={
                "count": len(unique_ids),
                "limit": MULTI_IDENTITY_READ_MAX_IDS,
            },
        )

    args = {"from": {"id": unique_ids}}
    options = _import_object_get_options(
        _dedupe_fields(["id", *fields]),
        platform=platform,
    )
    result = read(OBJECT_GET_URI, args, options)
    if not isinstance(result, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} readback must be a JSON object.",
            details={"actual_type": type(result).__name__},
        )
    rows = _rows(result)
    if len(rows) > MULTI_IDENTITY_READ_MAX_IDS:
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} returned more rows than the bounded identity-read limit.",
            details={
                "count": len(rows),
                "limit": MULTI_IDENTITY_READ_MAX_IDS,
            },
        )

    rows_by_key: dict[str, list[dict[str, Any]]] = {}
    malformed_rows: list[dict[str, Any]] = []
    extra_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        object_id = row.get("id")
        if not _valid_object_id(object_id):
            malformed_rows.append({"index": index, "row": row})
            continue
        key = _identity_key(object_id)
        rows_by_key.setdefault(key, []).append(row)
        if key not in expected_by_key:
            extra_rows.append({"index": index, "row": row})

    missing_ids = [
        object_id
        for key, object_id in expected_by_key.items()
        if key not in rows_by_key
    ]
    duplicate_ids = [
        expected_by_key.get(key, values[0].get("id"))
        for key, values in rows_by_key.items()
        if len(values) != 1
    ]
    exact = not (missing_ids or duplicate_ids or extra_rows or malformed_rows)
    return {
        "args": args,
        "options": options,
        "result": dict(result),
        "rows_by_key": rows_by_key,
        "missing_ids": missing_ids,
        "duplicate_ids": duplicate_ids,
        "extra_rows": extra_rows,
        "malformed_rows": malformed_rows,
        "exact": exact,
    }


def _prove_omitted_object_list_empty(
    object_id: Any,
    list_name: str,
    *,
    read: ReadCall,
    platform: str | None = None,
    documented_list: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Prove absence independently of a missing owner return projection.

    Only fixed operation-owned lists or exact certified Inner/Marker/legacy
    reference-Playlist profiles enter this compatibility path. WAQL list selection is distinct from the legacy transform.select relationship enum.
    One returned member is sufficient to disprove emptiness; never enumerate
    an unbounded list or treat a failed/malformed query as an empty result.
    """
    from .documented_list_fields import owned_inner_identity, is_manual_marker_list_source, legacy_playlist_authority
    certified_legacy_playlist = (list_name == "Playlist" and isinstance(documented_list, Mapping)
        and documented_list.get("scope", {}).get("scope_kind") == "object"
        and documented_list["scope"].get("scope_value") == object_id
        and legacy_playlist_authority(documented_list) is not None)
    from .metadata_plugin_placement import direct_metadata_list_authority
    certified_direct_metadata = (list_name == "Metadata" and isinstance(documented_list, Mapping)
        and documented_list.get("scope", {}).get("scope_value") == object_id
        and direct_metadata_list_authority(documented_list))
    certified_metadata = (list_name in {"Metadata", "Playlist"} and isinstance(documented_list, Mapping)
        and documented_list.get("scope", {}).get("scope_kind") == "object"
        and documented_list["scope"].get("scope_value") == object_id
        and owned_inner_identity(documented_list, {"Metadata": 5570560, "Playlist": 5636096}[list_name]) is not None)
    certified_marker = (list_name == "Markers" and isinstance(documented_list, Mapping)
        and documented_list.get("scope", {}).get("scope_value") == object_id
        and is_manual_marker_list_source(documented_list))
    if (
        (list_name not in {"RTPC", "Effects"} and not certified_metadata and not certified_direct_metadata and not certified_marker and not certified_legacy_playlist)
        or not isinstance(object_id, str)
        or not _PLUGIN_GUID.fullmatch(object_id)
    ):
        raise OperationContractError(
            "INVALID_READBACK", "Empty-list proof requires a fixed list and canonical owner GUID.",
        )
    args = {"waql": f'from object "{object_id}" select @{list_name} take 1'}
    options = _import_object_get_options(("id",), platform=platform)
    result = read(OBJECT_GET_URI, args, options)
    evidence = {
        "uri": OBJECT_GET_URI,
        "args": args,
        "options": options,
        "result": dict(result) if isinstance(result, Mapping) else result,
    }
    if not isinstance(result, Mapping) or set(result) != {"return"} or result.get("return") != []:
        raise OperationContractError(
            "INVALID_READBACK",
            "An omitted object-list field requires an independently empty list readback.",
            details={"object_id": object_id, "field": f"@{list_name}", "emptiness_readback": evidence},
        )
    return evidence


def _read_direct_children(object_id: Any, *, fields: Sequence[str], read: ReadCall) -> list[dict[str, Any]]:
    return _rows(
        read(
            OBJECT_GET_URI,
            {"from": {"id": [object_id]}, "transform": [{"select": ["children"]}]},
            {"return": list(fields)},
        )
    )


def _dedupe_fields(fields: Sequence[Any]) -> list[str]:
    result: list[str] = []
    for field_name in fields:
        if isinstance(field_name, str) and field_name and field_name not in result:
            result.append(field_name)
    return result


def _valid_object_id(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (str, int)) and value != ""
OBJECT_GET_TYPES_URI = "ak.wwise.core.object.getTypes"
OBJECT_LIST_SNAPSHOT_FIELDS = (
    "id",
    "name",
    "type",
    "path",
    "parent",
    "owner",
    "notes",
)


def _read_object_type_catalog(read: ReadCall) -> tuple[ObjectTypeMetadataRecord, ...]:
    result = read(OBJECT_GET_TYPES_URI, {}, {})
    try:
        records = parse_get_types_result(result)
    except SemanticValidationError as exc:
        raise OperationContractError("INVALID_READBACK", str(exc), details=exc.as_dict()) from exc
    if not records:
        raise OperationContractError("INVALID_READBACK", "object.getTypes returned no object types.")
    return records


def _require_object_class_id(value: Any) -> None:
    if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
        raise OperationContractError("INVALID_READBACK", "Object class identity must be a live unsigned 32-bit integer.")


def _object_class_matches(actual: Any, expected: Any) -> bool:
    return (type(actual) is int and type(expected) is int
        and 0 <= expected <= 0xFFFFFFFF and actual == expected)


def _object_type_matches(actual: Any, spec: Mapping[str, Any], *, actual_class_id: Any = None) -> bool:
    class_proof = spec.get("documented_list_element_class", spec.get("documented_list_owner_class", spec.get("planned_reference_target_class", spec.get("structural_class_id"))))
    expected_class = class_proof if class_proof is not None else spec.get("class_id")
    if not (_object_class_matches(actual_class_id, expected_class)
            and isinstance(actual, str) and bool(actual)):
        return False
    inner = spec.get("inner_identity")
    if inner is not None:
        return (inner.get("kind") == "source-certified-owned-inner/v1"
            and _object_class_matches(actual_class_id, inner.get("element_class_id"))
            and actual == inner.get("native_type"))
    if class_proof is not None:
        return True
    return _ordinary_object_type_matches(actual, spec)


def _read_object_list_rows_with_evidence(
    object_id: Any,
    list_name: str,
    *,
    fields: Sequence[str],
    read: ReadCall,
    platform: str | None = None,
    context: str,
    allow_missing_empty: bool = False,
    version: str | None = None,
    documented_list: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve one object list without using an invalid transform selector.

    Legacy ``object.get.transform.select`` supports hierarchy relationships,
    not dynamic object-list accessors.  Read the owner's ``@List`` accessor,
    validate its complete bounded GUID set, then resolve those GUIDs in one
    ordinary multi-ID read.
    """

    try:
        canonical_name = normalize_object_list_name(
            list_name,
            request_path="object_list.name",
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc

    list_field = f"@{canonical_name}"
    owner_args = {"from": {"id": [object_id]}}
    owner_options = _import_object_get_options(
        ("id", list_field),
        platform=platform,
    )
    owner_result = read(OBJECT_GET_URI, owner_args, owner_options)
    if not isinstance(owner_result, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} owner readback must be a JSON object.",
        )
    owner_rows = _rows(owner_result)
    if (
        len(owner_rows) != 1
        or not _same_identity(owner_rows[0].get("id"), object_id)
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} owner must resolve exactly once by canonical ID.",
            details={"object_id": object_id, "rows": owner_rows},
        )
    owner_row = owner_rows[0]
    compatibility_normalization: dict[str, Any] | None = None
    if list_field not in owner_row:
        if canonical_name == "Metadata" and documented_list is not None:
            from .documented_list_fields import prove_source_owned_empty_list
            try:
                compatibility_normalization = prove_source_owned_empty_list(documented_list, owner_row, read=read, platform=platform)
            except (ValueError, KeyError, TypeError) as exc:
                raise OperationContractError("INVALID_READBACK", str(exc)) from exc
            raw_references = []
        elif (version in {"2021.1", "2022.1", "2023.1", "2024.1", "2025.1"} and canonical_name in {"RTPC", "Effects"}
                or version in {"2023.1", "2024.1", "2025.1"} and canonical_name == "Markers"
                or version == "2025.1" and canonical_name == "Playlist"):
            from .documented_list_fields import resolve_live_list_evidence, prove_source_owned_empty_list
            try:
                source = resolve_live_list_evidence(version, object_id, canonical_name, read=read)
                compatibility_normalization = prove_source_owned_empty_list(source, owner_row, read=read, platform=platform)
            except (ValueError, KeyError, TypeError) as exc:
                raise OperationContractError("INVALID_READBACK", str(exc)) from exc
            raw_references = []
        elif allow_missing_empty and set(owner_row) == {"id"}:
            emptiness_readback = _prove_omitted_object_list_empty(
                object_id, canonical_name, read=read, platform=platform,
            )
            raw_references: Any = []
            compatibility_normalization = {
                "kind": "missing-empty-object-list",
                "field": list_field,
                "observed_row_keys": ["id"],
                "normalized_value": [],
                "emptiness_readback": emptiness_readback,
            }
        else:
            raise OperationContractError(
                "INVALID_READBACK",
                f"{context} owner readback must contain a {list_field} array.",
                details={"object_id": object_id, "row": owner_row},
            )
    else:
        raw_references = owner_row[list_field]
    if not isinstance(raw_references, list):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} owner readback must contain a {list_field} array.",
            details={"object_id": object_id, "row": owner_row},
        )
    if len(raw_references) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError(
            "LIST_SNAPSHOT_LIMIT_EXCEEDED",
            f"{context} exceeds the complete object-list snapshot limit.",
            details={
                "list": canonical_name,
                "count": len(raw_references),
                "limit": operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES,
            },
        )

    reference_ids: list[str] = []
    reference_keys: set[str] = set()
    for index, reference in enumerate(raw_references):
        reference_id = (
            reference.get("id") if isinstance(reference, Mapping) else None
        )
        if (
            not isinstance(reference_id, str)
            or not _PLUGIN_GUID.fullmatch(reference_id)
        ):
            raise OperationContractError(
                "INVALID_READBACK",
                f"Every {list_field} member must expose a canonical Wwise GUID.",
                details={"index": index, "entry": reference},
            )
        key = _identity_key(reference_id)
        if key in reference_keys:
            raise OperationContractError(
                "INVALID_READBACK",
                f"{context} contains a duplicate member GUID.",
                details={"list": canonical_name, "index": index, "id": reference_id},
            )
        reference_keys.add(key)
        reference_ids.append(reference_id)

    owner_readback: dict[str, Any] = {
        "role": f"{context}-owner",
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

    detail_read = _bounded_multi_identity_read(
        reference_ids,
        fields=fields,
        read=read,
        context=f"{context} detail",
        platform=platform,
    )
    readbacks.append(
        {
            "role": f"{context}-members",
            "uri": OBJECT_GET_URI,
            "args": detail_read["args"],
            "options": detail_read["options"],
            "result": detail_read["result"],
        }
    )
    if not detail_read["exact"]:
        raise OperationContractError(
            "INVALID_READBACK",
            f"{context} detail readback does not exactly match the owner's complete GUID list.",
            details={
                "list": canonical_name,
                "owner_ids": reference_ids,
                "missing_ids": detail_read["missing_ids"],
                "duplicate_ids": detail_read["duplicate_ids"],
                "extra_rows": detail_read["extra_rows"],
                "malformed_rows": detail_read["malformed_rows"],
            },
        )
    rows_by_key = detail_read["rows_by_key"]
    rows = [
        rows_by_key[_identity_key(reference_id)][0]
        for reference_id in reference_ids
    ]
    if not all(
        isinstance(row.get("id"), str)
        and _PLUGIN_GUID.fullmatch(row["id"])
        for row in rows
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            f"Every {list_field} detail row must expose a canonical Wwise GUID.",
            details={"rows": rows},
        )
    return rows, readbacks


def _read_object_list(
    object_id: Any,
    list_name: str,
    *,
    fields: Sequence[str],
    read: ReadCall,
    platform: str | None = None,
    version: str | None = None,
) -> list[dict[str, Any]]:
    rows, _readbacks = _read_object_list_rows_with_evidence(
        object_id,
        list_name,
        fields=fields,
        read=read,
        platform=platform,
        context="object-list snapshot",
        version=version,
    )
    return rows


def _resolve_object_type(
    requested: str,
    *,
    catalog: Sequence[ObjectTypeMetadataRecord],
) -> ObjectTypeMetadataRecord:
    token = _object_type_token(requested)
    matches = [row for row in catalog if token in {_object_type_token(row.name), _object_type_token(row.type)}]
    if len(matches) != 1:
        raise OperationContractError(
            "INVALID_OBJECT_TYPE",
            "Object type must resolve to exactly one live getTypes row.",
            details={"requested": requested, "matches": [row.as_dict() for row in matches]},
        )
    row = matches[0]
    _require_object_class_id(row.class_id)
    forbidden = {
        "workunit",
        "effect",
        "source",
        "audiodevice",
        "metadata",
        "musicclip",
        "musicclipmidi",
        "musicsequence",
        "musictracksequence",
        "stinger",
        "musicstinger",
    }
    if _object_type_token(row.type) in forbidden or _object_type_token(row.name) in forbidden:
        raise OperationContractError(
            "UNSUPPORTED_OBJECT_TYPE",
            "The closed object-tree DSL does not create Work Units, plug-ins, Metadata, Clips, Sequences, or Stingers.",
            details={"requested": requested, "resolved": row.as_dict()},
        )
    return row


def _resolve_import_audio_source_class(version, *, catalog):
    from .metadata_catalog import ObjectTypeCatalogStore
    pinned = ObjectTypeCatalogStore().load(version).by_name(
        "AudioSource" if version == "2021.1" else "AudioFileSource")
    matches = [row for row in catalog if pinned is not None
        and row.class_id == pinned.class_id and row.name == pinned.name and row.type == pinned.type]
    if len(matches) != 1 or len([row for row in catalog if pinned is not None and row.class_id == pinned.class_id]) != 1:
        raise OperationContractError("INVALID_OBJECT_TYPE", "Imported AudioFileSource requires its version-pinned semantic class and one matching live getTypes row.")
    _require_object_class_id(matches[0].class_id)
    return matches[0]


def _absolute_live_object_path(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.startswith("\\"):
        raise OperationContractError(
            "INVALID_READBACK",
            f"{field} must be an absolute Wwise object path.",
            details={"field": field, "actual": value},
        )
    return value


def _is_strict_descendant_object_path(path: str, owned_root_path: str) -> bool:
    root = owned_root_path.rstrip("\\")
    if not root:
        return path != "\\" and path.startswith("\\")
    return path != root and path.startswith(root + "\\")
