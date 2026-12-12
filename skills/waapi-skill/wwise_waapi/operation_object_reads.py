"""Bounded object reads and canonical row checks shared by operation families."""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .builders.identity import OBJECT_GET_URI
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .operation_contracts import OperationContractError, ReadCall
from .operation_readbacks import identity_key as _identity_key, object_rows as _rows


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
