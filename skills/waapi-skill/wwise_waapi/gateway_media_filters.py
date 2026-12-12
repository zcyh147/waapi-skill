"""Validate bounded Media Pool filters and their exact numeric representation."""

from __future__ import annotations

import math
import os
import stat
from pathlib import Path
from typing import Any, Mapping

from .gateway_errors import GatewayInputError
from .media_build_business_contracts import MEDIA_POOL_GET_URI


MAX_MEDIA_POOL_RESULTS = 200


MAX_MEDIA_POOL_FILTERS = 16


MAX_MEDIA_POOL_DATABASES = 8


MAX_MEDIA_POOL_RETURN_FIELDS = 32


MAX_MEDIA_POOL_SEARCH_TEXT_CHARS = 1024


MAX_MEDIA_POOL_FILTER_TOKEN_CHARS = 256


MAX_MEDIA_POOL_FILTER_VALUE_CHARS = 4096


MEDIA_POOL_FLOAT_FILTER_FIELDS_BY_VERSION: Mapping[str, frozenset[str]] = {
    "2025.1": frozenset({"WAV/Duration"}),
}


def canonicalize_bounded_direct_call_request(
    api: str,
    version: str,
    request_args: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply exact versioned WAAPI numeric representations after schema validation."""

    normalized = dict(request_args)
    float_fields = (
        MEDIA_POOL_FLOAT_FILTER_FIELDS_BY_VERSION.get(version)
        if api == MEDIA_POOL_GET_URI
        else None
    )
    if not float_fields:
        return normalized

    filters = request_args.get("filters")
    if not isinstance(filters, list):
        return normalized

    normalized_filters: list[Any] = []
    for index, raw_filter in enumerate(filters):
        if not isinstance(raw_filter, Mapping):
            normalized_filters.append(raw_filter)
            continue
        item = dict(raw_filter)
        value = item.get("value")
        if (
            item.get("type") == "field"
            and item.get("field") in float_fields
            and type(value) is int
        ):
            try:
                canonical_value = float(value)
            except OverflowError as exc:
                raise GatewayInputError(
                    f"mediaPool.get filters[{index}].value for {item['field']} "
                    "must be exactly representable as a finite WAAPI double"
                ) from exc
            if not math.isfinite(canonical_value) or int(canonical_value) != value:
                raise GatewayInputError(
                    f"mediaPool.get filters[{index}].value for {item['field']} "
                    "must be exactly representable as a finite WAAPI double"
                )
            item["value"] = canonical_value
        normalized_filters.append(item)
    normalized["filters"] = normalized_filters
    return normalized


def validate_bounded_direct_call_request(
    api: str,
    request_args: Mapping[str, Any],
    request_options: Mapping[str, Any],
) -> None:
    """Apply URI-specific ceilings that reflected schemas do not express."""

    if api != MEDIA_POOL_GET_URI:
        return
    max_results = request_args.get("maxResults")
    if (
        not isinstance(max_results, int)
        or isinstance(max_results, bool)
        or not 1 <= max_results <= MAX_MEDIA_POOL_RESULTS
    ):
        raise GatewayInputError(
            "mediaPool.get requires an explicit maxResults between 1 and "
            f"{MAX_MEDIA_POOL_RESULTS}"
        )
    filters = request_args.get("filters", [])
    databases = request_args.get("databases", [])
    return_fields = request_options.get("return", [])
    if not isinstance(filters, list):
        raise GatewayInputError("mediaPool.get filters must be an array")
    if not isinstance(databases, list):
        raise GatewayInputError("mediaPool.get databases must be an array")
    if not isinstance(return_fields, list):
        raise GatewayInputError("mediaPool.get return must be an array")
    if len(filters) > MAX_MEDIA_POOL_FILTERS:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_FILTERS} filters"
        )
    if len(databases) > MAX_MEDIA_POOL_DATABASES:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_DATABASES} databases"
        )
    if len(return_fields) > MAX_MEDIA_POOL_RETURN_FIELDS:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_RETURN_FIELDS} return fields"
        )
    if len(set(return_fields)) != len(return_fields):
        raise GatewayInputError("mediaPool.get return fields must be unique")
    if not all(isinstance(item, str) and item for item in databases):
        raise GatewayInputError("mediaPool.get databases must contain non-empty strings")
    if len(set(databases)) != len(databases):
        raise GatewayInputError("mediaPool.get databases must be unique")
    for index, raw_filter in enumerate(filters):
        _validate_media_pool_filter(raw_filter, index=index)
    search_text = request_args.get("searchText")
    if isinstance(search_text, str) and len(search_text) > MAX_MEDIA_POOL_SEARCH_TEXT_CHARS:
        raise GatewayInputError(
            "mediaPool.get searchText exceeds the reviewed "
            f"{MAX_MEDIA_POOL_SEARCH_TEXT_CHARS}-character limit"
        )


def _validate_media_pool_filter(raw_filter: Any, *, index: int) -> None:
    path = f"mediaPool.get filters[{index}]"
    if not isinstance(raw_filter, Mapping):
        raise GatewayInputError(f"{path} must be an object")
    filter_type = raw_filter.get("type")
    if filter_type == "field":
        required = {"type", "field", "operator", "value"}
        allowed = required
    elif filter_type == "audioDescription":
        required = {"type", "value"}
        allowed = required | {"weight"}
    elif filter_type == "audioSimilarity":
        required = {"type", "value"}
        allowed = required | {"weight"}
    else:
        raise GatewayInputError(
            f"{path}.type must be field, audioDescription, or audioSimilarity"
        )
    actual = set(raw_filter)
    missing = sorted(required - actual)
    unknown = sorted(actual - allowed)
    if missing or unknown:
        raise GatewayInputError(
            f"{path} does not match the closed {filter_type} filter shape; "
            f"missing={missing}, unknown={unknown}"
        )

    value = raw_filter.get("value")
    if filter_type == "field":
        field = raw_filter.get("field")
        operator = raw_filter.get("operator")
        if (
            not isinstance(field, str)
            or not field
            or len(field) > MAX_MEDIA_POOL_FILTER_TOKEN_CHARS
        ):
            raise GatewayInputError(
                f"{path}.field must be a non-empty string of at most "
                f"{MAX_MEDIA_POOL_FILTER_TOKEN_CHARS} characters"
            )
        if (
            not isinstance(operator, str)
            or not operator
            or len(operator) > MAX_MEDIA_POOL_FILTER_TOKEN_CHARS
        ):
            raise GatewayInputError(
                f"{path}.operator must be a non-empty string of at most "
                f"{MAX_MEDIA_POOL_FILTER_TOKEN_CHARS} characters"
            )
        if isinstance(value, str):
            if len(value) > MAX_MEDIA_POOL_FILTER_VALUE_CHARS:
                raise GatewayInputError(
                    f"{path}.value exceeds the "
                    f"{MAX_MEDIA_POOL_FILTER_VALUE_CHARS}-character limit"
                )
        elif (
            not _is_finite_waapi_number(value)
        ):
            raise GatewayInputError(
                f"{path}.value must be a finite number or bounded string"
            )
        return

    if not isinstance(value, str) or not value:
        raise GatewayInputError(f"{path}.value must be a non-empty string")
    if len(value) > MAX_MEDIA_POOL_FILTER_VALUE_CHARS:
        raise GatewayInputError(
            f"{path}.value exceeds the "
            f"{MAX_MEDIA_POOL_FILTER_VALUE_CHARS}-character limit"
        )
    weight = raw_filter.get("weight", 1.0)
    if (
        not _is_finite_waapi_number(weight)
        or not 0 <= weight <= 1
    ):
        raise GatewayInputError(
            f"{path}.weight must be a finite number from 0 through 1"
        )
    if filter_type == "audioDescription":
        return

    source = Path(value)
    if not source.is_absolute():
        raise GatewayInputError(
            f"{path}.value must be an absolute regular audio-file path"
        )
    try:
        file_mode = source.lstat().st_mode
    except OSError as exc:
        raise GatewayInputError(
            f"{path}.value must name an existing absolute regular audio file"
        ) from exc
    if stat.S_ISLNK(file_mode) or not stat.S_ISREG(file_mode):
        raise GatewayInputError(
            f"{path}.value must name a non-symlink regular audio file"
        )
    if not os.access(source, os.R_OK):
        raise GatewayInputError(f"{path}.value must be readable")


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
