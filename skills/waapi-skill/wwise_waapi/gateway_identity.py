"""Canonical Wwise identities and narrowly scoped exact-object absence normalization."""

from __future__ import annotations

from typing import Any, Mapping

from .business_declarations import MAX_BUSINESS_NAME_BYTES, MAX_BUSINESS_PATH_BYTES
from .gateway_contracts import OBJECT_GET_URI
from .gateway_errors import GatewayInputError


MAX_BUSINESS_OBJECT_PATH_SEGMENTS = 64


def _business_object_path_from_segments(values: Any) -> str:
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= MAX_BUSINESS_OBJECT_PATH_SEGMENTS
    ):
        raise GatewayInputError(
            "Business object path requires 1.."
            f"{MAX_BUSINESS_OBJECT_PATH_SEGMENTS} ordered path segments."
        )
    segments: list[str] = []
    for value in values:
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value.encode("utf-8")) > MAX_BUSINESS_NAME_BYTES
            or "\\" in value
            or "/" in value
            or '"' in value
            or "<" in value
            or ">" in value
            or any(
                ord(character) < 32
                or ord(character) == 127
                or character in {"\u2028", "\u2029"}
                for character in value
            )
        ):
            raise GatewayInputError(
                "Each business object path segment must be one bounded literal name "
                "without a path separator or Wwise type syntax."
            )
        segments.append(value)
    path = "\\" + "\\".join(segments)
    if len(path.encode("utf-8")) > MAX_BUSINESS_PATH_BYTES:
        raise GatewayInputError(
            "Business object path segments exceed the fixed path byte limit."
        )
    return path


def normalize_exact_object_absence(
    *,
    api: str,
    args: Mapping[str, Any] | None,
    result: Mapping[str, Any],
    exact_object_lookup: bool = False,
) -> dict[str, Any]:
    """Normalize Wwise's unknown-object error for one exact object.get lookup.

    Wwise versions differ on whether a missing GUID/path returns an empty
    ``return`` array or ``ak.wwise.query.unknown_object``.  For an exact
    single-identity lookup these mean the same thing.  Broader WAQL/search
    failures remain errors and are never swallowed.
    """

    if (
        result.get("ok") is True
        or api != OBJECT_GET_URI
        or not (exact_object_lookup or _single_exact_lookup(args))
        or result.get("error_code") != "WaapiRequestFailed"
    ):
        return dict(result)
    error_uri = result.get("waapi_error_uri")
    error_details = result.get("waapi_error_details")
    if error_uri == "ak.wwise.query.unknown_object":
        source = "ak.wwise.query.unknown_object"
    elif error_uri == "ak.wwise.query.invalid_query" and _structured_contains_object_not_found(error_details):
        source = "ak.wwise.query.invalid_query:object-not-found"
    else:
        return dict(result)
    message = str(result.get("message") or "")
    original = {
        "error_code": result.get("error_code"),
        "waapi_error_uri": error_uri,
        "waapi_error_details": error_details,
        "message": message,
        "evidence_path": result.get("evidence_path"),
    }
    return {
        **dict(result),
        "ok": True,
        "result": {"return": []},
        "error_code": None,
        "message": "Exact object identity is absent; normalized to an empty object.get result.",
        "normalization": {
            "kind": "exact-object-absence",
            "source": source,
            "original": original,
        },
    }


def _single_exact_lookup(args: Mapping[str, Any] | None) -> bool:
    if not isinstance(args, Mapping):
        return False
    if set(args) != {"from"}:
        return False
    source = args.get("from")
    if not isinstance(source, Mapping) or set(source) not in ({"id"}, {"path"}):
        return False
    values = source.get("id", source.get("path"))
    if not (
        isinstance(values, list)
        and len(values) == 1
        and isinstance(values[0], str)
    ):
        return False
    value = values[0]
    if "id" in source:
        return _canonical_guid(value)
    return _canonical_wwise_path(value)


def _normalize_wwise_identity_path(value: Any) -> str | None:
    """Normalize hierarchy separators and case for exact-path identity checks."""

    if not isinstance(value, str) or not value:
        return None
    normalized = value.replace("/", "\\")
    if not normalized.startswith("\\"):
        return None
    segments = [segment for segment in normalized.split("\\") if segment]
    if not segments:
        return "\\"
    return ("\\" + "\\".join(segments)).casefold()


def _canonical_wwise_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("\\"):
        return False
    if value != "\\" and (value.startswith("\\\\") or value.endswith("\\") or "\\\\" in value):
        return False
    if "/" in value or '"' in value:
        return False
    if any(ord(character) < 32 or ord(character) == 127 or character in {"\u2028", "\u2029"} for character in value):
        return False
    return value == "\\" or all(segment for segment in value[1:].split("\\"))


def _canonical_guid(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 38 or value[0] != "{" or value[-1] != "}":
        return False
    body = value[1:-1]
    if tuple(index for index, character in enumerate(body) if character == "-") != (8, 13, 18, 23):
        return False
    return all(character in "0123456789abcdefABCDEF-" for character in body)


def _structured_contains_object_not_found(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    message = value.get("message")
    return isinstance(message, str) and "object not found" in message.casefold()
