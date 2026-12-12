"""Resolve custom kinds and field meanings against live object metadata."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .builders.metadata import parse_get_types_result
from .dispatcher import WwiseDispatcher
from .gateway_errors import GatewayInputError
from .gateway_reads import transaction_read_call
from .gateway_transport import GatewayConnection
from .metadata_cache import GET_TYPES_URI as CACHE_GET_TYPES_URI
from .metadata_discovery import DEFAULT_METADATA_DISCOVERY_LIMIT, discover_metadata
from .object_query_outputs import QUERY_FIELD_MODES
from .object_query_schema import SELECTED_REQUIRED_RETURN_FIELDS


def _bind_custom_kind_from_live_types(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    context: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Resolve one user-facing custom kind against the live type inventory."""

    selection = getattr(args, "query_type_selection", None)
    if selection is not None:
        from wwise_waapi.metadata_discovery import resolve_metadata_type_name_selection
        args.object_type = resolve_metadata_type_name_selection(
            read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version),
            context=context, selection=selection)
        return None
    meaning = getattr(args, "custom_kind_meaning", None) or getattr(
        args,
        "metadata_custom_kind_meaning",
        None,
    )
    if meaning is None:
        return None
    read = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    records = parse_get_types_result(read(CACHE_GET_TYPES_URI, {}, {}), require_identity=False)

    def lexical(value: str) -> str:
        return "".join(character.casefold() for character in value if character.isalnum())

    needle = lexical(meaning)
    exact = [record for record in records if isinstance(record.name, str) and lexical(record.name) == needle]
    matches = exact or [
        record
        for record in records
        if needle and isinstance(record.name, str) and (needle in lexical(record.name) or lexical(record.name) in needle)
    ]
    if len(matches) != 1:
        return {
            "metadata_authority": "live-waapi",
            "meaning": meaning,
            "candidate_count": len(matches),
            "candidates": [dict(record.raw) for record in matches[:8]],
            "repair": "refine --custom-kind until one live Wwise type matches",
        }
    args.object_type = matches[0].name
    return None


def _bind_query_custom_fields_from_live_metadata(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
) -> dict[str, Any] | None:
    """Bind business field meanings to exact live query projection accessors.

    Returns a structured clarification payload when any meaning is ambiguous;
    otherwise mutates only the current invocation's compiled projection facts.
    """

    meanings = tuple(getattr(args, "query_custom_field_meanings", ()) or ())
    if not meanings:
        return None
    selected_observations = []
    read = transaction_read_call(dispatcher, connection=connection, version=detected_version)
    def selection_read(uri, native_args, options):
        observed = read(uri, native_args, options)
        selected_observations.append({"api": uri, "args": native_args, "result": observed})
        return observed
    discovery = discover_metadata(
        read_call=selection_read,
        queries=meanings,
        object_type=args.object_type,
        object=args.path if args.path is not None else args.object_id,
        limit=DEFAULT_METADATA_DISCOVERY_LIMIT,
    )
    candidates = {
        candidate.get("name"): candidate
        for candidate in discovery.candidates
        if isinstance(candidate.get("name"), str)
    }
    bindings = list(getattr(args, "query_output_bindings", ()) or ())
    unresolved: list[dict[str, Any]] = []
    for query_result in discovery.query_results:
        meaning = query_result.get("query")
        names = query_result.get("candidate_names")
        if not isinstance(meaning, str) or not isinstance(names, list):
            unresolved.append(
                {
                    "meaning": meaning,
                    "candidate_names": names if isinstance(names, list) else [],
                }
            )
            continue
        exact_names: list[str] = []
        for name in names:
            candidate = candidates.get(name)
            metadata = candidate.get("metadata") if isinstance(candidate, Mapping) else None
            display = metadata.get("display") if isinstance(metadata, Mapping) else None
            display_name = display.get("name") if isinstance(display, Mapping) else None
            if (
                isinstance(name, str)
                and name.casefold() == meaning.casefold()
            ) or (
                isinstance(display_name, str)
                and display_name.casefold() == meaning.casefold()
            ):
                exact_names.append(name)
        selected_names = exact_names if len(exact_names) == 1 else names
        if len(selected_names) != 1:
            unresolved.append({"meaning": meaning, "candidate_names": names})
            continue
        candidate = candidates.get(selected_names[0])
        if isinstance(candidate, Mapping) and candidate.get("kind") == "unknown" and args.object_id is not None:
            from wwise_waapi.reference_kind_evidence import certify_query_candidate
            candidate = certify_query_candidate(candidate, version=detected_version, object_id=args.object_id, read=selection_read)
        if isinstance(candidate, Mapping):
            candidates[selected_names[0]] = candidate
        kind = candidate.get("kind") if isinstance(candidate, Mapping) else None
        token = candidate.get("name") if isinstance(candidate, Mapping) else None
        if kind not in {"property", "reference"} or not isinstance(token, str):
            unresolved.append({"meaning": meaning, "candidate_names": names})
            continue
        for mode in QUERY_FIELD_MODES:
            if meaning not in getattr(args, mode.selected_attribute):
                continue
            if kind not in mode.bindings:
                allowed = ", ".join(mode.bindings)
                raise GatewayInputError(f"{mode.option} only admits live {allowed} fields; no data query was dispatched")
            binding_kind, prefix = mode.bindings[kind]
            bindings.append((binding_kind, f"{prefix}{token}", token))
    if unresolved:
        for entry in unresolved:
            meaning = entry.get("meaning")
            entry["requested_options"] = [
                mode.option for mode in QUERY_FIELD_MODES
                if meaning in getattr(args, mode.selected_attribute)
            ]
        requested_options = list(dict.fromkeys(option for entry in unresolved for option in entry["requested_options"]))
        return {
            "metadata_authority": "live-waapi",
            "unresolved": unresolved,
            "repair": "refine each unresolved meaning until one live field matches, retaining its disclosed requested_options: " + ", ".join(requested_options),
        }
    native_fields = [binding[1] for binding in bindings if binding[0] not in {"derived", "related_identity"}]
    if len(set(native_fields)) != len(native_fields):
        raise GatewayInputError(
            "query-object live field discovery resolved duplicate result fields"
        )
    args.query_reference_kind_proofs = [candidate['kind_evidence'] for candidate in candidates.values() if candidate.get('kind_evidence')]
    args.query_field_selection = selected_observations
    native_fields = list(dict.fromkeys(binding[1] for binding in bindings if binding[0] != "derived"))
    args.query_output_bindings = tuple(bindings)
    args.query_return_fields = (*SELECTED_REQUIRED_RETURN_FIELDS, *native_fields)
    return None
