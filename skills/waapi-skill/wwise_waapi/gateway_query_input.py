"""Compile business object selectors, predicates and outputs before connecting."""

from __future__ import annotations

import argparse
import json
import math
import re
from typing import Any, Mapping, Sequence

from .builders.query import (
    ADVANCED_QUERY_CONTRACT,
    MAX_QUERY_TAKE,
    build_advanced_object_get_query,
    build_object_get_query,
    query_return_scope_options,
)
from .business_declarations import resolve_semantic_kind
from .gateway_config import resolve_catalog_versions
from .gateway_errors import GatewayInputError
from .gateway_identity import _business_object_path_from_segments
from .gateway_query_identity import (
    _require_exact_identity_return_field,
    _require_explicit_query_bound,
)
from .gateway_query_originals import (
    ORIGINAL_FILE_REFERENCE_MATCH_TYPE,
    ORIGINAL_FILE_REFERENCE_RETURN_FIELDS,
    original_file_reference_match_requested,
    validate_original_file_reference_match_input,
)
from .metadata_discovery import MAX_METADATA_DISCOVERY_NAME_CHARS
from .object_query_outputs import (
    DECLARED_QUERY_RETURN_SPELLINGS,
    QUERY_FIELD_MODES,
    available_query_outputs,
    query_output_detail,
)
from .object_query_related import (
    RELATED_FIELD_MODES,
    fixed_related_bindings,
    parse_related_request,
    related_native_fields,
)
from .object_query_schema import (
    MAX_QUERY_BUSINESS_OUTPUTS,
    MAX_QUERY_CUSTOM_FIELD_CHARS,
    MAX_QUERY_CUSTOM_OUTPUTS,
    QUERY_BUSINESS_KINDS,
    QUERY_BUSINESS_KIND_PREDICATE,
    QUERY_BUSINESS_PREDICATES,
    QUERY_BUSINESS_RELATIONSHIPS,
    QUERY_BUSINESS_VIEWS,
    QUERY_FIXED_KIND_TYPES,
    SELECTED_REQUIRED_RETURN_FIELDS,
)


def _query_sequence_condition(version, condition):
    """Reuse the ordinary business vocabulary and literal/type compiler."""
    if 'field_condition' in condition:
        from wwise_waapi.object_query_field_conditions import parse_field_condition
        field = condition['field_condition']
        parse_field_condition([field[key] for key in ('mode','meaning','comparison','value')])
        return None  # Actual class/GUID metadata must bind before compilation.
    name, value = condition['condition'], condition['value']
    if name == QUERY_BUSINESS_KIND_PREDICATE:
        if value not in QUERY_BUSINESS_KINDS:
            raise GatewayInputError('related matching kind-is requires a disclosed business kind')
        predicates = _query_kind_predicates(value, version=version)
    else:
        if name not in QUERY_BUSINESS_PREDICATES:
            raise GatewayInputError('related matching requires a disclosed business condition')
        field, operator, value_type = QUERY_BUSINESS_PREDICATES[name]
        predicates = [(field,operator,value_type,value)]
    from wwise_waapi.builders.query import _where_clause
    return _where_clause(typed_query_predicates(argparse.Namespace(where=predicates)))


def _query_kind_predicates(
    name: str,
    *,
    version: str,
) -> tuple[tuple[str, str, str, str], ...]:
    """Compile one closed query kind into exact native type discriminators."""

    fixed_type = QUERY_FIXED_KIND_TYPES.get(name)
    if fixed_type is not None:
        return (("type", "=", "string", fixed_type),)
    kind = resolve_semantic_kind(name, version=version)
    native_type = (
        "Sound" if name in {"sound-sfx", "sound-voice"} else kind.native_object_type
    )
    predicates: list[tuple[str, str, str, str]] = [
        ("type", "=", "string", native_type)
    ]
    if name in {"sound-sfx", "sound-voice"}:
        predicates.append(
            (
                "@IsVoice",
                "=",
                "boolean",
                "true" if name == "sound-voice" else "false",
            )
        )
    return tuple(predicates)


def preflight_query_object_input(args: argparse.Namespace, *, env: Mapping[str, str]) -> None:
    """Reject closed query input errors before opening a WAAPI transport."""

    relationships = tuple(getattr(args, "relationships", ()) or ())
    args.object_ids = None
    if args.short_id_kind is not None and args.short_id is None:
        raise GatewayInputError("--short-id-kind requires the --short-id source")
    if args.short_id is not None:
        if not 0 <= args.short_id <= 4294967295 or args.max_results is None:
            raise GatewayInputError("query-object --short-id requires uint32 0..4294967295 and explicit --max-results 1..1000")
        from wwise_waapi.short_id_query_sources import short_id_query
        (short_id_version,) = resolve_catalog_versions(args, env=env)
        try:
            args.short_id_query_args, args.short_id_query_options = short_id_query(short_id_version, number=args.short_id, kind=args.short_id_kind)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        # Validate all requested business semantics before transport. Live
        # resolution replaces this compiler-only placeholder with proven GUIDs.
        args.object_ids = ("{00000000-0000-0000-0000-000000000000}",)
    business_view = getattr(args, "business_view", None)
    if business_view is not None:
        if not (
            getattr(args, "path_segments", None)
            or getattr(args, "object_id", None)
        ):
            raise GatewayInputError(
                "query-object --view requires one exact object path or GUID."
            )
        if any(
            (
                relationships,
                getattr(args, "business_outputs", None),
                getattr(args, "related_outputs", None),
                *(getattr(args, option[2:].replace("-", "_"), None) for option in RELATED_FIELD_MODES),
                getattr(args, "custom_field_meanings", None),
                getattr(args, "override_source_value_meanings", None),
                getattr(args, "local_reference_meanings", None),
                getattr(args, "business_predicates", None),
                getattr(args, "where_field", None),
                args.max_results is not None,
            )
        ):
            raise GatewayInputError(
                "query-object --view owns its complete projection and exact-object "
                "bound; do not combine it with relationship, include, predicate, "
                "custom-field, or max-results options."
            )
    if "event-actions" in relationships:
        if relationships != ("event-actions",):
            raise GatewayInputError(
                "--relationship event-actions cannot be combined with another "
                "relationship."
            )
        if not (
            getattr(args, "path_segments", None)
            or getattr(args, "object_id", None)
        ):
            raise GatewayInputError(
                "--relationship event-actions requires one exact Event path or GUID."
            )
        if args.max_results not in {None, 100}:
            raise GatewayInputError(
                "--relationship event-actions owns the fixed 100-row bound; omit "
                "--max-results or pass exactly 100."
            )
        args.max_results = 100
    for key in ("platform", "language"):
        selected = getattr(args, f"query_{key}", None) or []
        if len(selected) > 1:
            raise GatewayInputError(f"query-object --{key} accepts one exact selection")
        setattr(args, f"query_{key}", selected[0] if selected else None)
    try:
        query_return_scope_options(platform=args.query_platform, language=args.query_language)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    (projection_version,) = resolve_catalog_versions(args, env=env)
    _compile_query_business_projection(args, version=projection_version)
    from wwise_waapi.object_query_field_conditions import parse_field_condition
    try:
        args.query_field_conditions = tuple(parse_field_condition(values) for values in args.where_field)
        if len(args.query_field_conditions) > MAX_QUERY_CUSTOM_OUTPUTS:
            raise ValueError('Field conditions exceed the existing custom-meaning declaration budget')
        signatures = [json.dumps({**item['field_condition'],'meaning':' '.join(item['field_condition']['meaning'].split()).casefold()},sort_keys=True) for item in args.query_field_conditions]
        if len(signatures)!=len(set(signatures)):
            raise ValueError('Root field conditions must be unique')
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    args.where = []
    args.select = [
        QUERY_BUSINESS_RELATIONSHIPS[value]
        for value in getattr(args, "relationships", ()) or ()
    ]
    if getattr(args, "path_segments", None):
        args.path = _business_object_path_from_segments(args.path_segments)
    if getattr(args, "query_id", None):
        args.query = args.query_id
    if getattr(args, "query_path_segments", None):
        args.query = _business_object_path_from_segments(
            ["Queries", *args.query_path_segments]
        )
    if getattr(args, "semantic_kind", None):
        (kind_version,) = resolve_catalog_versions(args, env=env)
        kind_predicates = _query_kind_predicates(
            args.semantic_kind,
            version=kind_version,
        )
        args.object_type = kind_predicates[0][3]
        args.where.extend(kind_predicates[1:])
    custom_kind_meaning = getattr(args, "custom_kind_meaning", None)
    type_selection = getattr(args, "query_type_selection", None)
    if type_selection is not None and (not isinstance(type_selection, str) or len(type_selection) > 256):
        raise GatewayInputError("--type-selection requires one bounded Gateway-disclosed type selection")
    if custom_kind_meaning is not None and (
        not isinstance(custom_kind_meaning, str)
        or not custom_kind_meaning
        or custom_kind_meaning != custom_kind_meaning.strip()
        or len(custom_kind_meaning) > MAX_METADATA_DISCOVERY_NAME_CHARS
    ):
        raise GatewayInputError(
            "--custom-kind must be one bounded, trimmed user-facing type meaning"
        )
    for intent, value in getattr(args, "business_predicates", ()):
        if intent == QUERY_BUSINESS_KIND_PREDICATE:
            (kind_version,) = resolve_catalog_versions(args, env=env)
            if value not in QUERY_BUSINESS_KINDS:
                raise GatewayInputError(
                    "--predicate kind-is must use one disclosed business kind"
                )
            args.where.extend(_query_kind_predicates(value, version=kind_version))
            continue
        native = QUERY_BUSINESS_PREDICATES.get(intent)
        if native is None:
            raise GatewayInputError(
                "--predicate BUSINESS_CONDITION must be one of: "
                + ", ".join(sorted(QUERY_BUSINESS_PREDICATES))
            )
        field, operator, value_type = native
        args.where.append((field, operator, value_type, value))
    if getattr(args, "advanced_waql", None) is not None:
        if args.query_custom_field_meanings:
            raise GatewayInputError(
                "--advanced-waql does not accept --include-field, --include-override-source-value or --include-local-reference because an exact "
                "live metadata scope cannot be derived; use a scoped business query"
            )
        if args.business_predicates or args.relationships:
            raise GatewayInputError(
                "--advanced-waql cannot be combined with --predicate or "
                "--relationship"
            )
        if args.max_results is None:
            raise GatewayInputError(
                "--advanced-waql requires --max-results"
            )
        (advanced_version,) = resolve_catalog_versions(args, env=env)
        args.advanced_query_preview = build_advanced_object_get_query(
            {
                "contract": ADVANCED_QUERY_CONTRACT,
                "waql": args.advanced_waql,
                "return": list(args.query_return_fields),
                "max_results": args.max_results,
            },
            version=advanced_version,
            platform=args.query_platform,
            language=args.query_language,
        )
        return

    if args.query_custom_field_meanings:
        exact_object_scope = args.path is not None or args.object_id is not None or args.short_id is not None
        type_scope = (
            args.object_type is not None or custom_kind_meaning is not None or type_selection is not None
        )
        if args.select:
            raise GatewayInputError(
                "custom field output modes cannot be combined with --relationship because "
                "the post-traversal result type is not one exact metadata scope; "
                "use a closed --include business field"
            )
        if not (type_scope or exact_object_scope):
            raise GatewayInputError(
                "custom field output modes require a --kind/--custom-kind source or one exact "
                "path/GUID source so the Gateway can "
                "bind one live metadata scope"
            )

    args.take = args.max_results
    if original_file_reference_match_requested(args):
        (preflight_version,) = resolve_catalog_versions(args, env=env)
        validate_original_file_reference_match_input(
            args,
            version=preflight_version,
        )
        build_object_get_query(
            type=ORIGINAL_FILE_REFERENCE_MATCH_TYPE,
            take=MAX_QUERY_TAKE,
            return_fields=ORIGINAL_FILE_REFERENCE_RETURN_FIELDS,
            version=preflight_version,
            platform=args.query_platform,
            language=args.query_language,
        )
        return

    if not any(
        (
            args.path is not None,
            args.object_id is not None,
            args.object_type is not None,
            args.search is not None,
            args.query is not None,
            args.short_id is not None,
            custom_kind_meaning is not None,
            type_selection is not None,
        )
    ):
        raise GatewayInputError(
            "query-object requires one business source or --advanced-waql"
        )

    if custom_kind_meaning is None and type_selection is None:
        where = typed_query_predicates(args)
        return_fields = args.query_return_fields
        _require_exact_identity_return_field(args, return_fields)
        (preflight_version,) = resolve_catalog_versions(args, env=env)
        build_object_get_query(
            path=args.path,
            object_id=args.object_id,
            object_ids=args.object_ids,
            type=args.object_type,
            search=args.search,
            query=args.query,
            where=where,
            select=tuple(args.select or ()),
            take=args.take,
            return_fields=return_fields,
            version=preflight_version,
            platform=args.query_platform,
            language=args.query_language,
        )
    _require_explicit_query_bound(args)


def _compile_query_business_projection(args: argparse.Namespace, *, version: str) -> None:
    """Compile stable business output names into exact object.get accessors."""

    requested = list(getattr(args, "business_outputs", ()) or ())
    business_view = getattr(args, "business_view", None)
    if business_view is not None:
        requested.extend(QUERY_BUSINESS_VIEWS[business_view])
    if "event-actions" in tuple(getattr(args, "relationships", ()) or ()):
        requested.extend(
            output
            for output in ("action-type", "target")
            if output not in requested
        )
    mode_meanings = [(mode, list(getattr(args, mode.input_attribute, ()) or ())) for mode in QUERY_FIELD_MODES]
    related = list(getattr(args, "related_outputs", ()) or ())
    if len(requested) + len(related) > MAX_QUERY_BUSINESS_OUTPUTS:
        raise GatewayInputError(
            f"query-object accepts at most {MAX_QUERY_BUSINESS_OUTPUTS} total --include/--include-related values"
        )
    related_custom = [(option, list(getattr(args, option[2:].replace("-", "_"), ()) or ())) for option in RELATED_FIELD_MODES]
    if sum(len(values) for _, values in mode_meanings) + sum(len(values) for _, values in related_custom) > MAX_QUERY_CUSTOM_OUTPUTS:
        raise GatewayInputError(
            "query-object accepts at most "
            f"{MAX_QUERY_CUSTOM_OUTPUTS} custom field meanings"
        )
    if len(set(requested)) != len(requested):
        raise GatewayInputError("query-object --include values must be unique")

    bindings: list[tuple[str, str, Any]] = []
    for name in requested:
        if name not in available_query_outputs(version):
            detail = query_output_detail(version, name)
            supported = detail["supported_versions"]
            alternative = detail.get("alternative", {}).get("guidance")
            raise GatewayInputError(f"query-object --include {name} is available in Wwise {', '.join(supported)}; selected version is {version}"
                                    + (f"; {alternative}" if alternative else ""))
        native, output = available_query_outputs(version)[name]
        kind = ("declared_return" if name in DECLARED_QUERY_RETURN_SPELLINGS
                else "derived" if native is None else "business")
        bindings.append((kind, native or output, output))

    try:
        requests = [parse_related_request(version, list(values), "--include-related", root=True) for values in related]
        requests.extend(parse_related_request(version, list(values), option)
            for option, occurrences in related_custom for values in occurrences)
        from wwise_waapi.object_query_related import related_sequence_specs
        for request in requests:
            for spec in related_sequence_specs(version,request):
                for stage in spec['stages']:
                    if stage['selection'] == 'matching': _query_sequence_condition(version,stage)
                if 'condition' in spec.get('reducer',{}):
                    _query_sequence_condition(version,spec['reducer']['condition'])
        signatures = [(request["option"], tuple((kind, value if kind == 'sequence' else " ".join(value.split()).casefold()) for kind, value in request["hops"]),
                       " ".join(request["terminal"].split()).casefold()) for request in requests]
        if len(set(signatures)) != len(signatures):
            raise ValueError("query-object related declarations must be unique")
        args.query_related_requests = tuple(requests)
        args.query_related_version = version
        args.query_related_has_lists = any(kind in {"list", "sequence", "context", "guid"} for request in requests for kind, _ in request["hops"])
        args.query_related_preparation_required = any(request["option"] != "--include-related" or
            any(kind != "relation" for kind, _ in request["hops"]) for request in requests)
        if not args.query_related_has_lists:
            bindings.extend(fixed_related_bindings(version, requests))
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc

    def bounded_custom_meaning(value: Any, option: str) -> str:
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value) > MAX_QUERY_CUSTOM_FIELD_CHARS
            or any(ord(character) < 32 or ord(character) == 127 for character in value)
            or any(character in value for character in ('"', "'", "\\", ";"))
        ):
            raise GatewayInputError(
                f"{option} must be one bounded user-facing field meaning"
            )
        return value

    def unique_meanings(values: Sequence[str], option: str) -> list[str]:
        normalized = [bounded_custom_meaning(value, option) for value in values]
        if len({" ".join(value.split()).casefold() for value in normalized}) != len(normalized):
            raise GatewayInputError(f"query-object {option} meanings must be unique")
        return normalized

    selected_modes = []
    meanings_by_key = {}
    for mode, values in mode_meanings:
        normalized = unique_meanings(values, mode.option)
        if mode.option != "--include-field" and any("@" in meaning for meaning in normalized):
            raise GatewayInputError(f"{mode.option} requires a user-facing field meaning, not accessor text")
        for value in normalized:
            meanings_by_key.setdefault(" ".join(value.split()).casefold(), value)
        selected_modes.append((mode, normalized))
    # One live discovery serves the same meaning requested in different modes.
    args.query_custom_field_meanings = tuple(meanings_by_key.values())
    for mode, values in selected_modes:
        setattr(args, mode.selected_attribute, tuple(meanings_by_key[" ".join(value.split()).casefold()] for value in values))

    native_fields = [binding[1] for binding in bindings if binding[0] not in {"derived", "related_identity"}]
    if len(set(native_fields)) != len(native_fields):
        raise GatewayInputError(
            "query-object requested the same native result field more than once"
        )
    native_fields = list(dict.fromkeys(binding[1] for binding in bindings if binding[0] != "derived"))
    if args.query_related_requests:
        try:
            related_native_fields(bindings, SELECTED_REQUIRED_RETURN_FIELDS)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    args.query_output_bindings = tuple(bindings)
    args.query_derived_outputs = tuple(binding[2] for binding in bindings if binding[0] == "derived")
    if args.query_derived_outputs:
        if (args.advanced_waql is not None or args.query_platform is None or args.query_language is None):
            raise GatewayInputError("2021.1 active-source derivation requires a closed business query and explicit platform and language; advanced shapes remain #181 work")
    args.query_return_fields = (
        *SELECTED_REQUIRED_RETURN_FIELDS,
        *native_fields,
    )


def typed_query_predicates(args: argparse.Namespace) -> Any:
    """Return repeated typed simple predicates."""

    predicates: list[dict[str, Any]] = []
    for field, operator, value_type, raw_value in args.where:
        if value_type == "string":
            value: Any = raw_value
        elif value_type == "integer":
            if re.fullmatch(r"-?(0|[1-9][0-9]*)", raw_value) is None:
                raise GatewayInputError("--where integer values must be canonical")
            value = int(raw_value)
        elif value_type == "number":
            try:
                value = float(raw_value)
            except ValueError as exc:
                raise GatewayInputError("--where number values must be numeric") from exc
            if not math.isfinite(value):
                raise GatewayInputError("--where number values must be finite")
        elif value_type == "boolean":
            if raw_value not in {"true", "false"}:
                raise GatewayInputError("--where boolean values must be true or false")
            value = raw_value == "true"
        else:
            raise GatewayInputError(
                "--where TYPE must be string, integer, number, or boolean"
            )
        predicates.append({"field": field, "operator": operator, "value": value})
    return predicates or None
