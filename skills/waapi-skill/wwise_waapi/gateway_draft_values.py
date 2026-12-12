"""Decode bounded business values for operation-specific declarations."""

from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping, Sequence

from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import BoundFieldHandle
from .gateway_errors import BusinessFieldInputError, GatewayInputError
from .gateway_json_input import parse_json_object
from .operation_registry import audio_import_business_contract, operation_business_contract


def _parse_business_value(value_type: str, raw: str, *, field: str) -> Any:
    if value_type in {"string", "reference"}:
        return raw
    if value_type == "boolean":
        if raw not in {"true", "false"}:
            raise GatewayInputError(f"{field} requires true or false")
        return raw == "true"
    if value_type == "integer":
        try:
            value = int(raw)
        except ValueError as exc:
            raise GatewayInputError(f"{field} requires an integer") from exc
        if str(value) != raw and not (value == 0 and raw == "-0"):
            raise GatewayInputError(f"{field} requires a canonical integer")
        return value
    if value_type == "number":
        try:
            value = float(raw)
        except ValueError as exc:
            raise GatewayInputError(f"{field} requires a number") from exc
        if not math.isfinite(value):
            raise GatewayInputError(f"{field} requires a finite number")
        return value
    raise GatewayInputError(f"{field} has an unsupported business value type")


def _parse_bound_field_business_value(
    bound: BoundFieldHandle,
    raw: str,
    *,
    field: str,
    session: BusinessDeclarationSession,
) -> Any:
    """Parse one live field value, retaining only reviewed business units."""

    choices = bound.restrictions.get("enum_choices")
    if choices is not None and raw.startswith("choice:"):
        index = raw.removeprefix("choice:")
        if not re.fullmatch(r"0|[1-9][0-9]?", index) or int(index) >= len(choices):
            raise BusinessFieldInputError(
                "Copy one choice input returned for this field.",
                error_code="FIELD_CHOICE_UNAVAILABLE",
                details={"field": field, "choice_count": len(choices)},
            )
        return choices[int(index)]
    matches = [
        row["value"] for row in bound.restrictions.get("enum_labels", [])
        if row["label"] == raw
    ]
    literal = None
    if matches:
        try:
            literal = _parse_business_value(bound.value_type, raw, field=field)
        except GatewayInputError:
            pass
    candidate_values = set(matches)
    if matches and literal in (choices or []):
        candidate_values.add(literal)
    if len(candidate_values) > 1:
        raise BusinessFieldInputError(
            "This text identifies conflicting enum choices; copy the selected choice input.",
            error_code="FIELD_CHOICE_AMBIGUOUS",
            details={"field": field, "label": raw, "candidate_count": len(candidate_values),
                     "choices": bound.restrictions["enum_labels"],
                     "recovery": "copy value_input.choices[].input from field discovery"},
        )
    if matches:
        return matches[0]
    from wwise_waapi.business_fields import field_is_action_duration

    if field_is_action_duration(session, bound):
        matched = re.fullmatch(
            r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*"
            r"(ms|millisecond|milliseconds|s|sec|secs|second|seconds|秒)",
            raw.strip(),
            flags=re.IGNORECASE,
        )
        if matched is not None:
            value = float(matched.group(1))
            if matched.group(2).casefold() in {"ms", "millisecond", "milliseconds"}:
                value /= 1000.0
            if not math.isfinite(value):
                raise GatewayInputError(f"{field} requires a finite time value")
            return value
    return _parse_business_value(bound.value_type, raw, field=field)


def _new_control_input_business_value(args, session):
    """Parse the same closed class-field intent for both owned-input routes."""
    values = {}
    for handle, raw in args.new_control_input_field_value:
        if handle in values:
            raise GatewayInputError("Set each new Control Input property once")
        field = session.handles.bound_field(handle)
        values[handle] = _parse_bound_field_business_value(field, raw, field="new_control_input", session=session)
    return {"kind_handle": args.new_control_input_kind, "name": args.new_control_input_name,
        "field_values": values,
        **({"notes": args.new_control_input_notes} if args.new_control_input_notes is not None else {})}


def _parse_audio_import_business_fields(
    session: BusinessDeclarationSession,
    pairs: Sequence[Sequence[str]],
    *,
    switch_value: str | None = None,
    allow_switch_value_pair: bool = True,
    field_value_pairs: Sequence[Sequence[str]] = (),
    dialogue_event_handle: str | None = None,
    dialogue_event_parent_handle: str | None = None,
    dialogue_event_name: str | None = None,
    dialogue_condition: Sequence[Sequence[str]] = (),
    dialogue_probability: float | None = None,
    dialogue_weight: float | None = None,
    event_parent_handle: str | None = None,
    event_name: str | None = None,
    event_action: str | None = None,
) -> dict[str, Any]:
    raw_field_types = audio_import_business_contract(
        session.context.wwise_version
    )["field_value_types"]
    if not isinstance(raw_field_types, Mapping):  # pragma: no cover - Registry invariant
        raise GatewayInputError("audio import business field contract is invalid")
    field_types = dict(raw_field_types)
    fields: dict[str, Any] = {}
    literal_pairs = [*pairs]
    if switch_value is not None:
        literal_pairs.append(("switch_value", switch_value))
    generic_pair_count = len(pairs)
    for index, pair in enumerate(literal_pairs):
        if len(pair) != 2:
            raise GatewayInputError("business --field requires FIELD VALUE")
        name, raw = pair
        if (
            name == "switch_value"
            and not allow_switch_value_pair
            and index < generic_pair_count
        ):
            raise GatewayInputError(
                "Per-declaration switch_value requires the dedicated "
                "--switch-value business argument"
            )
        value_type = field_types.get(name)
        if value_type is None:
            raise GatewayInputError(
                f"Unknown audio import business field {name!r}; use a disclosed stable field"
            )
        if name in fields:
            raise GatewayInputError(f"Business field {name!r} was supplied twice")
        fields[name] = _parse_business_value(value_type, raw, field=name)
    if field_value_pairs:
        dynamic: dict[str, Any] = {}
        for pair in field_value_pairs:
            if len(pair) != 2:
                raise GatewayInputError(
                    "business --field-value requires FIELD_HANDLE VALUE"
                )
            handle, raw = pair
            if handle in dynamic:
                raise GatewayInputError("One Field Handle was supplied twice")
            bound = session.handles.bound_field(handle)
            dynamic[handle] = _parse_bound_field_business_value(
                bound,
                raw,
                field=bound.token,
                session=session,
            )
        fields["field_values"] = dynamic
    if dialogue_event_handle is not None or dialogue_event_parent_handle is not None or dialogue_event_name is not None or dialogue_condition or dialogue_probability is not None or dialogue_weight is not None:
        if dialogue_event_handle is not None:
            if dialogue_event_parent_handle is not None or dialogue_event_name is not None:
                raise GatewayInputError("Existing Dialogue Event handle cannot be combined with parent/name creation fields")
            fields["dialogue_event"] = {"event_handle":dialogue_event_handle}
        else:
            if dialogue_event_parent_handle is None or dialogue_event_name is None:
                raise GatewayInputError("Dialogue Event requires an existing --dialogue-event-handle or both creation parent/name fields")
            fields["dialogue_event"] = {"parent_handle": dialogue_event_parent_handle, "name": dialogue_event_name}
        if dialogue_condition:
            fields["dialogue_event"]["conditions"] = [{"group_handle": group, "value_handle": value} for group, value in dialogue_condition]
        for key, value in (("probability", dialogue_probability), ("weight", dialogue_weight)):
            if value is not None: fields["dialogue_event"][key] = value
    event_parts = (event_parent_handle, event_name, event_action)
    if any(value is not None for value in event_parts):
        if event_parent_handle is None or event_name is None:
            raise GatewayInputError(
                "Event creation requires --event-parent-handle and --event-name together"
            )
        fields["event"] = {
            "parent_handle": event_parent_handle,
            "name": event_name,
            "action": event_action or "Play",
        }
    return fields


def _parse_object_graph_business_fields(
    session: BusinessDeclarationSession,
    operation: str,
    pairs: Sequence[Sequence[str]],
    *,
    field_value_pairs: Sequence[Sequence[str]] = (),
) -> dict[str, Any]:
    declaration = operation_business_contract(operation, session.context.wwise_version)[
        "declaration"
    ]
    raw_field_types = declaration.get("field_value_types")
    if not isinstance(raw_field_types, Mapping):
        raise GatewayInputError("object graph business field contract is invalid")
    fields: dict[str, Any] = {}
    for pair in pairs:
        if len(pair) != 2:
            raise GatewayInputError("business --field requires FIELD VALUE")
        name, raw = pair
        value_type = raw_field_types.get(name)
        if not isinstance(value_type, str):
            raise GatewayInputError(
                f"Unknown object graph business field {name!r}; use a disclosed stable field"
            )
        if name in fields:
            raise GatewayInputError(f"Business field {name!r} was supplied twice")
        if name in {"music_playlist", "music_transitions"} and value_type == name:
            if name == "music_transitions":
                from wwise_waapi.music_transitions import MAX_BYTES
            else:
                from wwise_waapi.music_playlist import MAX_BYTES
            if len(raw.encode("utf-8")) > MAX_BYTES:
                raise GatewayInputError(name + " exceeds its UTF-8 byte limit")
            fields[name] = parse_json_object(raw, name)
        else:
            fields[name] = _parse_business_value(value_type, raw, field=name)
    if field_value_pairs:
        dynamic: dict[str, Any] = {}
        for pair in field_value_pairs:
            if len(pair) != 2:
                raise GatewayInputError(
                    "business --field-value requires FIELD_HANDLE VALUE"
                )
            handle, raw = pair
            if handle in dynamic:
                raise GatewayInputError("One Field Handle was supplied twice")
            bound = session.handles.bound_field(handle)
            if operation in {"object.create", "object.set"} and bound.field_kind == "reference" and raw.strip() == "null":
                dynamic[handle] = None
            elif operation in {"object.create", "object.set"} and bound.field_kind == "reference" and raw.lstrip().startswith("{"):
                try:
                    dynamic[handle] = json.loads(raw)
                except ValueError as exc:
                    raise GatewayInputError("Inline curve input requires a closed curve_points document") from exc
            elif operation in {"object.create", "object.set"} and bound.field_kind in {"reference", "list"} and raw.lstrip().startswith("["):
                try:
                    value = json.loads(raw)
                except ValueError as exc:
                    raise GatewayInputError("Reference arrays require a JSON array of bound object handles") from exc
                if not isinstance(value, list) or len(value) > 32 or not all(isinstance(item, str) for item in value):
                    raise GatewayInputError("Reference arrays require at most 32 bound object handles")
                dynamic[handle] = value
            else:
                dynamic[handle] = _parse_bound_field_business_value(
                    bound,
                    raw,
                    field="bound business field",
                    session=session,
                )
        fields["field_values"] = dynamic
    return fields
