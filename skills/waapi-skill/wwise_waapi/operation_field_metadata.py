"""Read, cache and validate live field metadata in a single preview."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .builders.metadata import (
    bind_get_property_info_result,
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    GET_PROPERTY_INFO_URI,
    parse_get_property_info_result,
    parse_property_and_reference_names_result,
    PropertyInfoMetadataRecord,
)
from .operation_contracts import OperationContractError, ReadCall
from .operation_object_reads import _PLUGIN_GUID
from .operation_readbacks import identity_key as _identity_key, same_identity as _same_identity


OBJECT_IS_PROPERTY_ENABLED_URI = "ak.wwise.core.object.isPropertyEnabled"
PLATFORM_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "minLength": 1,
    "description": "Exact platform GUID or unique Wwise platform name.",
}


def _read_property_info(
    read: ReadCall,
    *,
    name: str,
    object_id: Any | None = None,
    class_id: int | None = None,
    reference_kind_version: str | None = None,
) -> PropertyInfoMetadataRecord:
    args: dict[str, Any] = {"property": name}
    if object_id is not None:
        args["object"] = object_id
    elif class_id is not None:
        args["classId"] = class_id
    else:  # pragma: no cover - internal invariant
        raise AssertionError("object_id or class_id is required")
    try:
        result = read(GET_PROPERTY_INFO_URI, args, {})
        if isinstance(result, Mapping) and ("name" not in result or "type" not in result):
            names = parse_property_and_reference_names_result(read(
                GET_PROPERTY_AND_REFERENCE_NAMES_URI, ({"object": object_id} if object_id is not None else {"classId": class_id}), {},
            ))
            info = bind_get_property_info_result(result, field_token=name, available_names=tuple(row.name for row in names))
        else:
            info = parse_get_property_info_result(result)
    except SemanticValidationError as exc:
        raise OperationContractError("INVALID_METADATA", str(exc), details=exc.as_dict()) from exc
    if info.name != name:
        raise OperationContractError(
            "INVALID_METADATA",
            "getPropertyInfo returned metadata for a different field.",
            details={"requested": name, "actual": info.name},
        )
    if reference_kind_version is not None and object_id is not None:
        from .reference_kind_evidence import certify
        info = certify(info, version=reference_kind_version, object_id=object_id, read=read)
    if reference_kind_version is not None and class_id is not None:
        from .reference_kind_evidence import certify_class
        info = certify_class(info, version=reference_kind_version, class_id=class_id, read=read)
    if info.type is None and not info.is_reference:
        raise OperationContractError("FIELD_TYPE_UNAVAILABLE", "Native metadata does not certify a scalar value type.", details={"property": name, "unavailable_facts": ["type"]})
    return info


def _read_property_info_cached(
    read: ReadCall,
    *,
    cache: dict[tuple[str, str, str], PropertyInfoMetadataRecord],
    name: str,
    object_id: Any | None = None,
    class_id: int | None = None,
    reference_kind_version: str | None = None,
) -> PropertyInfoMetadataRecord:
    """Read property metadata once per exact prepare-local object/class scope."""

    if (object_id is None) == (class_id is None):  # pragma: no cover - internal invariant.
        raise AssertionError("object_id or class_id must be supplied exclusively")
    if object_id is not None:
        scope_kind = "object"
        scope_value = _identity_key(object_id)
    else:
        if isinstance(class_id, bool) or not isinstance(class_id, int):
            raise OperationContractError(
                "INVALID_METADATA",
                "A class-scoped property metadata cache key requires one integer classId.",
                details={"class_id": class_id, "property": name},
            )
        scope_kind = "class"
        scope_value = str(class_id)
    cache_key = (scope_kind, scope_value, name.casefold())
    cached = cache.get(cache_key)
    if cached is not None:
        if cached.name != name:
            raise OperationContractError(
                "INVALID_METADATA",
                "Cached property metadata does not match the exact requested field token.",
                details={"requested": name, "actual": cached.name},
            )
        return cached
    info = _read_property_info(
        read,
        name=name,
        object_id=object_id,
        class_id=class_id,
        reference_kind_version=reference_kind_version,
    )
    cache[cache_key] = info
    return info


def _require_platform_field_enabled(
    read: ReadCall,
    *,
    object_id: Any,
    field_name: str,
    platform: str,
) -> None:
    result = read(
        OBJECT_IS_PROPERTY_ENABLED_URI,
        {"object": object_id, "property": field_name, "platform": platform},
        {},
    )
    enabled = result.get("return") if isinstance(result, Mapping) else None
    if not isinstance(enabled, bool):
        raise OperationContractError(
            "INVALID_READBACK",
            "isPropertyEnabled must return one boolean for an explicit platform.",
            details={"field": field_name, "platform": platform, "result": result},
        )
    if not enabled:
        raise OperationContractError(
            "PROPERTY_DISABLED_FOR_PLATFORM",
            "The requested property or reference is disabled for the explicit platform.",
            details={"field": field_name, "platform": platform},
        )


def _require_object_property_value(metadata: PropertyInfoMetadataRecord, value: Any) -> None:
    if not isinstance(metadata.type, str):
        raise OperationContractError("FIELD_TYPE_UNAVAILABLE", "Native metadata does not certify a scalar value type.", details={"property": metadata.name})
    property_type = metadata.type.casefold()
    if property_type in {"real32", "real64", "float", "double"}:
        valid = _is_finite_waapi_number(value)
    elif property_type in {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64", "integer"}:
        valid = not isinstance(value, bool) and isinstance(value, int)
    elif property_type in {"bool", "boolean"}:
        valid = isinstance(value, bool)
    elif property_type in {"string", "cstring"}:
        valid = isinstance(value, str)
    else:
        valid = False
    if not valid:
        raise OperationContractError(
            "INVALID_PROPERTY_VALUE",
            "Property value does not match live getPropertyInfo metadata.",
            details={"property": metadata.name, "metadata_type": metadata.type, "value": value},
        )
    restriction_type = metadata.restriction.get("type")
    if restriction_type == "range" and isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = metadata.restriction.get("min")
        maximum = metadata.restriction.get("max")
        if isinstance(minimum, (int, float)) and value < minimum or isinstance(maximum, (int, float)) and value > maximum:
            raise OperationContractError(
                "PROPERTY_VALUE_OUT_OF_RANGE",
                "Property value is outside the live metadata range.",
                details={"property": metadata.name, "value": value, "restriction": dict(metadata.restriction)},
            )
    if restriction_type == "enum":
        rows = metadata.restriction.get("values")
        allowed = [row.get("value") for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []
        if allowed and value not in allowed:
            raise OperationContractError(
                "PROPERTY_VALUE_NOT_ALLOWED",
                "Property value is not one of the live metadata enum values.",
                details={"property": metadata.name, "value": value, "allowed": allowed},
            )


def _is_finite_waapi_number(value: Any) -> bool:
    """Return whether a JSON number has one finite WAAPI double representation."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    try:
        converted = float(value)
    except (OverflowError, ValueError):
        return False
    return math.isfinite(converted)


def _require_object_reference_metadata(metadata: PropertyInfoMetadataRecord, *, allow_hierarchy=False) -> None:
    reference = metadata.is_reference
    if not reference:
        raise OperationContractError(
            "INVALID_REFERENCE",
            "Requested reference name does not expose reference metadata.",
            details={"reference": metadata.name, "metadata_type": metadata.type},
        )
    restrictions = metadata.restriction.get("restrictions")
    if not allow_hierarchy and isinstance(restrictions, list) and any(
        isinstance(row, Mapping) and row.get("childOfReference") is not None for row in restrictions
    ):
        raise OperationContractError(
            "CONSTRAINED_REFERENCE_BOUNDARY",
            "References constrained by another reference require a dedicated ordered operation.",
            details={"reference": metadata.name, "restriction": dict(metadata.restriction)},
        )


def _metadata_is_reference(info: PropertyInfoMetadataRecord) -> bool:
    return (
        (isinstance(info.type, str) and info.type.casefold() in {"reference", "objectreference"})
        or info.restriction.get("type") == "reference"
    )


def _non_empty_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a non-empty string.")
    return value


def _compound_platform_guid(value: Any) -> bool:
    return isinstance(value, str) and _PLUGIN_GUID.fullmatch(value) is not None


def _compound_project_platform(context: Any, platform: Any) -> bool:
    """Require one actual non-null project platform, not just GUID syntax."""
    if (not isinstance(context, Mapping) or not _compound_platform_guid(platform)
            or platform.lower() == "{00000000-0000-0000-0000-000000000000}"):
        return False
    rows = context.get("platforms")
    matches = [row for row in rows if isinstance(row, Mapping)
               and _compound_platform_guid(row.get("id")) and _same_identity(row["id"], platform)] if isinstance(rows, list) else []
    return len(matches) == 1
