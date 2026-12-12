"""Resolve exact metadata meaning and reject incompatible live field candidates."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .gateway_errors import BusinessFieldInputError, GatewayInputError
from .metadata_discovery import (
    MAX_METADATA_DISCOVERY_LIMIT,
    discover_metadata,
    metadata_typed_value_type,
)


def _normalized_business_field_meaning(value: str) -> str:
    return "".join(
        character for character in value.casefold() if character.isalnum()
    )


def _unique_exact_business_field_candidates(
    candidates: Sequence[Mapping[str, Any]],
    meaning: str,
) -> list[Mapping[str, Any]]:
    """Return one exact live token/display match, or no preferred candidate."""

    normalized_meaning = _normalized_business_field_meaning(meaning)
    exact: list[Mapping[str, Any]] = []
    for candidate in candidates:
        metadata = candidate.get("metadata")
        display = metadata.get("display") if isinstance(metadata, Mapping) else None
        labels = [candidate.get("name")]
        if isinstance(display, Mapping):
            labels.append(display.get("name"))
        if any(
            isinstance(label, str)
            and _normalized_business_field_meaning(label) == normalized_meaning
            for label in labels
        ):
            exact.append(candidate)
    return exact if len(exact) == 1 else []


def eligible_live_fields(
    args, binding, adapter, *, read_call, detected_version, source, bound_type,
    scope_kind, scope_value, discovery_scope, meanings,
):
    discovery = discover_metadata(
        read_call=read_call,
        queries=meanings,
        **discovery_scope,
        limit=MAX_METADATA_DISCOVERY_LIMIT,
        exact_field=meanings[0] if args.selection else None,
    )
    eligible: list[Mapping[str, Any]] = []
    incompatible: list[dict[str, Any]] = []
    for candidate in discovery.candidates:
        kind = candidate.get("kind")
        metadata = candidate.get("metadata")
        if not isinstance(metadata, Mapping):
            continue
        if binding.record.operation == "object.setReference" and scope_kind == "object" and kind == "unknown":
            from wwise_waapi.reference_kind_evidence import certify
            from wwise_waapi.builders.metadata import bind_get_property_info_result, GET_PROPERTY_INFO_URI
            native_info = read_call(GET_PROPERTY_INFO_URI, {"object": scope_value, "property": candidate["name"]}, {})
            info = bind_get_property_info_result(native_info, field_token=str(candidate["name"]),
                available_names=(str(candidate["name"]),))
            info = certify(info, version=detected_version, object_id=scope_value, read=read_call)
            if info.reference_kind_evidence:
                candidate = {**candidate, "kind": "reference", "kind_evidence": dict(info.reference_kind_evidence)}
                kind = "reference"
        if binding.record.operation in {"object.create", "object.set"} and scope_kind == "class" and kind == "unknown":
            from wwise_waapi.reference_kind_evidence import certify_class
            from wwise_waapi.builders.metadata import bind_get_property_info_result, GET_PROPERTY_INFO_URI
            native_info = read_call(GET_PROPERTY_INFO_URI, {"classId": scope_value, "property": candidate["name"]}, {})
            info = bind_get_property_info_result(native_info, field_token=str(candidate["name"]), available_names=(str(candidate["name"]),))
            info = certify_class(info, version=detected_version, class_id=scope_value, read=read_call)
            if info.reference_kind_evidence:
                candidate = {**candidate, "kind": "reference", "kind_evidence": dict(info.reference_kind_evidence)}
                kind = "reference"
        value_type = metadata_typed_value_type(str(metadata.get("type", "")))
        if binding.record.operation == "object.setProperty":
            accepted = kind == "property" and value_type is not None
        elif binding.record.operation == "object.setReference":
            accepted = kind == "reference"
        elif binding.record.operation == "object.setRTPC" and source is None:
            from wwise_waapi.owned_control_inputs import CONTROL_INPUT_CLASSES
            if bound_type.name not in CONTROL_INPUT_CLASSES or bound_type.class_id != CONTROL_INPUT_CLASSES[bound_type.name]:
                raise GatewayInputError("New Control Input fields require a selected Modulator type")
            accepted = kind == "property" and value_type is not None
        elif binding.record.operation == "object.setRTPC":
            supports = metadata.get("supports")
            rtpc = supports.get("rtpc") if isinstance(supports, Mapping) else None
            accepted = (
                kind == "property"
                and value_type in {"number", "integer"}
                and rtpc not in {None, False, "", "None", "none"}
            )
        elif binding.record.operation in {"object.set", "audio.import"}:
            accepted = (
                (kind == "property" and value_type is not None)
                or kind == "reference"
            )
        elif binding.record.operation == "object.createPlugin":
            accepted = (kind == "property" and value_type is not None) or kind == "reference"
        elif binding.record.operation == "object.create":
            accepted = (
                (kind == "property" and value_type is not None)
                or kind == "reference"
            )
        elif adapter.family == "core-project-object":
            accepted = (
                kind == "property" and value_type is not None
                if binding.record.operation
                in {
                    "ak.wwise.core.object.setRandomizer",
                    "ak.wwise.core.object.setStateProperties",
                }
                else (
                    (kind == "property" and value_type is not None)
                    or kind == "reference"
                )
            )
        else:
            supports = metadata.get("supports")
            accepted = (
                kind in {"property", "reference"}
                and (kind == "reference" or value_type is not None)
                and isinstance(supports, Mapping)
                and supports.get("unlink") is True
            )
        if accepted:
            eligible.append(candidate)
        else:
            unavailable_type = "type" not in metadata and kind != "reference"
            incompatible.append({
                "field": candidate.get("name"),
                **({"error_code": "FIELD_TYPE_UNAVAILABLE", "unavailable_facts": ["type"]}
                   if unavailable_type else {}),
                "reason": ("Native metadata omits the type needed to certify a typed field value"
                           if unavailable_type else "RTPC requires a numeric property with live RTPC support"
                           if binding.record.operation == "object.setRTPC"
                           else "Live field kind/type/support is incompatible with this operation"),
                "operation": binding.record.operation,
            })
    missing_meanings = [
        meaning
        for meaning in meanings
        if not any(
            any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate.get("matched_queries", [])
            )
            for candidate in eligible
        )
    ]
    if missing_meanings:
        raise BusinessFieldInputError(
            "Live field discovery found no compatible candidate for every requested meaning",
            details={
                "stage": "field_discovery", "object_handle": args.object_handle,
                "scope_kind": scope_kind, "draft_changed": False,
                "meaning_results": [
                    {"meaning": meaning, "candidate_count": 0, "match_status": "no_matches"}
                    for meaning in missing_meanings
                ],
                "candidate_count_scope": "returned_compatible_live_fields",
                "rejected_candidates": incompatible[:8],
                "fallback_detail_scan": dict(discovery.fallback_detail_scan),
                "recovery": (
                    "Inspect the exact field metadata or select a field with a certified type; no declaration was changed."
                    if any(row.get("error_code") == "FIELD_TYPE_UNAVAILABLE" for row in incompatible)
                    else "Refine the missing discovery meaning for this bound object; no declaration was changed."
                ),
            },
        )
    narrowed: list[Mapping[str, Any]] = []
    for meaning in meanings:
        matching = [
            candidate
            for candidate in eligible
            if any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate.get("matched_queries", [])
            )
        ]
        preferred = _unique_exact_business_field_candidates(matching, meaning)
        for candidate in preferred or matching:
            if candidate not in narrowed:
                narrowed.append(candidate)
    eligible = narrowed
    return eligible, incompatible
