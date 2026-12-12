"""Project native object rows and compose bounded read and selection continuations."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_copy
from .gateway_errors import GatewayResultShapeError
from .gateway_identity import _canonical_guid, _canonical_wwise_path
from .object_query_outputs import QUERY_FIELD_OUTPUT_GROUPS
from .object_query_schema import SELECTED_REQUIRED_RETURN_FIELDS


MAX_QUERY_MUTATION_SELECTION_CANDIDATES = 8


def _query_return_scope_argv(args: argparse.Namespace) -> list[str]:
    return [token for key in ("platform", "language")
            if getattr(args, f"query_{key}", None) is not None
            for token in (f"--{key}", getattr(args, f"query_{key}"))]


def _project_query_business_rows(
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
    *,
    identity_fields: Sequence[str] = SELECTED_REQUIRED_RETURN_FIELDS,
) -> list[dict[str, Any]]:
    """Rename Gateway-compiled native accessors into stable business fields."""

    root_conditions = getattr(args,'query_root_condition_plan',None)
    if root_conditions is not None:
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        try:
            root_conditions.validate(rows)
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc),details=exc.details,error_code=exc.code) from exc
    bindings = tuple(getattr(args, "query_output_bindings", ()) or ())
    proof = getattr(args, "query_related_scope_binding", None)
    list_plan = getattr(args, "query_related_list_plan", None)
    related_rows = None
    if list_plan is not None:
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        try:
            related_rows = list_plan.project(rows)
            args.query_related_scope_binding = list_plan.proof()
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    elif proof is not None:
        from wwise_waapi.object_query_related_runtime import RelatedQueryError, validate_related_observation
        try:
            validate_related_observation(rows, proof)
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    projected: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        item = {field: row[field] for field in identity_fields if field in row}
        missing_identity = [field for field in identity_fields if field not in row]
        unavailable = list(missing_identity)
        grouped: dict[str, dict[str, Any]] = {}
        related_groups: dict[str, dict[str, Any]] = {}
        for kind, native, output in bindings:
            if kind == "declared_return":
                # These finite spellings have no proven per-choice result key
                # or shape. Preserve one actual response, without attributing a
                # canonical key to an alias or overwriting colliding choices.
                continue
            if kind == "related_scope":
                continue
            if kind in {"related", "related_identity", "related_unavailable"}:
                if "row_indices" in output and row_index not in output["row_indices"]:
                    continue
                path = output["path"] if "path" in output else (("relation", output["relation"]),)
                context = item
                nested = related_groups
                for path_index, (slot, name) in enumerate(path):
                    if slot == "relation":
                        context = nested.setdefault(name, {})
                    else:
                        context = nested.setdefault(slot, {}).setdefault(name, {})
                    if path_index + 1 < len(path):
                        nested = context.setdefault("related", {})
                if kind == "related_unavailable":
                    context.setdefault("unavailable_field_requests", []).append({key: output[key]
                        for key in ("meaning", "requested_option", "reason")})
                    continue
                field = "object" if kind == "related_identity" else output["field"]
                group = None if kind == "related_identity" else output["group"]
                if native not in row:
                    missing = context.setdefault("unavailable_fields", [])
                    name = f"{group}.{field}" if group else field
                    if name not in missing:
                        missing.append(name)
                else:
                    if 'randomizer_value' in output:
                        from wwise_waapi.object_query_randomizer import validate_randomizer_value
                        from wwise_waapi.object_query_related_runtime import RelatedQueryError
                        try:
                            validate_randomizer_value(output['randomizer_value'], row[native], RelatedQueryError)
                        except RelatedQueryError as exc:
                            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
                    if 'function_value' in output:
                        from wwise_waapi.object_query_functions import validate_function_value
                        from wwise_waapi.object_query_related_runtime import RelatedQueryError
                        try:
                            validate_function_value(output['function_value'], row[native], RelatedQueryError)
                        except RelatedQueryError as exc:
                            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
                    if group is None and field == 'curve_points':
                        from wwise_waapi.object_query_local_lists import validate_curve_points
                        from wwise_waapi.object_query_related_runtime import RelatedQueryError
                        try:
                            validate_curve_points(args.query_related_version, row[native], RelatedQueryError)
                        except RelatedQueryError as exc:
                            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
                    target = context.setdefault(group, {}) if group else context
                    target[field] = row[native]
                if kind == "related_identity":
                    reference = row.get(native)
                    missing = [key for key in ("id", "name") if not isinstance(reference, Mapping) or key not in reference]
                    if isinstance(reference, Mapping) and not _canonical_guid(reference.get("id")) and "id" not in missing:
                        missing.append("id")
                    if missing:
                        context["identity_completeness"] = {"complete": False, "unavailable_fields": missing, "mutation_authority": False}
                continue
            group = QUERY_FIELD_OUTPUT_GROUPS.get(kind)
            if kind == 'business' and output == 'marker_records':
                from wwise_waapi.object_query_outputs import MARKER_RECORDS_RESULT_KEY, validate_marker_records
                native = MARKER_RECORDS_RESULT_KEY
                if native in row:
                    try:
                        validate_marker_records(row[native])
                    except ValueError as exc:
                        raise GatewayResultShapeError(str(exc),details={'id':row.get('id'),'output':'marker_records','native_key':native},error_code='QUERY_MARKER_RECORDS_SHAPE') from exc
            if native not in row:
                unavailable.append(f"{group}.{output}" if group else output)
                continue
            if group:
                grouped.setdefault(group, {})[output] = row[native]
            else:
                if kind == 'business' and output == 'curve_points':
                    from wwise_waapi.object_query_local_lists import validate_curve_points
                    from wwise_waapi.object_query_related_runtime import RelatedQueryError
                    try:
                        validate_curve_points(args.query_related_version, row[native], RelatedQueryError)
                    except RelatedQueryError as exc:
                        raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
                item[output] = row[native]
        declared = [native for kind, native, _ in bindings if kind == "declared_return"]
        if declared:
            item["declared_return_observation"] = {
                "selected_spellings": declared,
                "returned_values": {key: value for key, value in row.items()
                                    if key not in identity_fields},
            }
        for group in QUERY_FIELD_OUTPUT_GROUPS.values():
            if group in grouped:
                item[group] = grouped[group]
        if related_rows is not None:
            item.update(related_rows[row_index])
        if related_groups:
            item["related"] = related_groups
        if unavailable:
            item["unavailable_fields"] = unavailable
        if missing_identity:
            item["identity_completeness"] = {
                "complete": False,
                "unavailable_fields": missing_identity,
                "mutation_authority": False,
            }
        projected.append(item)
    return projected


def _query_incomplete_identity_observation(
    result: Mapping[str, Any], rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Retain the bounded native reply when identity facts cannot be certified."""

    def incomplete(value):
        return isinstance(value, Mapping) and ("identity_completeness" in value or any(incomplete(child) for child in value.values()))
    if any(incomplete(row) for row in rows):
        return {"native_observation": result["result"]}
    return {}


def _query_mutation_selection(
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Expose conditional exact-ID readbacks for a later selected mutation subset."""

    minimum = 1 if getattr(args, "short_id", None) is not None else 2
    if not minimum <= len(rows) <= MAX_QUERY_MUTATION_SELECTION_CANDIDATES:
        return None
    relationships = tuple(getattr(args, "relationships", ()) or ())
    if (
        relationships == ("event-actions",)
        or getattr(args, "business_view", None) is not None
    ):
        return None

    candidates: list[dict[str, Any]] = []
    for row in rows:
        object_id = row.get("id")
        name = row.get("name")
        object_type = row.get("type")
        path = row.get("path")
        if (
            not _canonical_guid(object_id)
            or not isinstance(name, str)
            or not name
            or not isinstance(object_type, str)
            or not object_type
            or not _canonical_wwise_path(path)
        ):
            return None
        candidates.append(
            {
                "id": object_id,
                "expected_identity": {
                    "name": name,
                    "type": object_type,
                    "path": path,
                },
                "copy_command": gateway_copy.operation_draft_copy_command(
                    [
                        "python",
                        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                        "gateway.py",
                        "query-object",
                        *_query_return_scope_argv(args),
                        "--exact-id",
                        object_id,
                    ]
                ),
            }
        )
    return {
        "contract": "waapi-skill.query-mutation-selection/v1",
        "activation": "later_user_selects_returned_candidates",
        "current_turn_action": "none",
        "required_before": [
            "read_operate_reference",
            "choose_operation",
        ],
        "later_selection_gate": {
            "execute": "each_selected_candidate.copy_command_exactly_once",
            "validate": "returned_name_type_and_path_equal_expected_identity",
            "unselected_candidates": "do_not_execute",
            "must_complete_before": [
                "read_operate_reference",
                "operations",
                "operation_schema",
                "draft_start",
            ],
            "skipping_is_invalid": True,
        },
        "instruction": (
            "On the later turn where the user selects returned candidates for "
            "mutation, the first Gateway actions must execute only each selected "
            "candidate's copy_command once and match its exact name, type, and "
            "path. Do not read the operate reference, list operations, request an "
            "operation schema, or start a Draft until this gate is complete."
        ),
        "candidates": candidates,
    }


def _query_business_continuations(
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return bounded copy-ready business reads implied by an exact hop."""

    relationships = tuple(getattr(args, "relationships", ()) or ())
    exact_source = args.path is not None or args.object_id is not None
    if (
        getattr(args, "business_view", None) == "sound-routing-diagnostics"
        and len(rows) == 1
    ):
        source = rows[0].get("active_source")
        bus = rows[0].get("output_bus")
        source_id = source.get("id") if isinstance(source, Mapping) else None
        bus_id = bus.get("id") if isinstance(bus, Mapping) else None
        continuations: list[dict[str, Any]] = []
        if _canonical_guid(source_id):
            continuations.append(
                {
                    "purpose": "read the exact active source file and language",
                    "source_id": source_id,
                    "next_command": gateway_copy.transaction_next_command(
                        "query-object",
                        [
                            "query-object",
                            *_query_return_scope_argv(args),
                            "--exact-id",
                            source_id,
                            "--include",
                            "original-file-path",
                            "--include",
                            "source-language",
                        ],
                    ),
                }
            )
        if _canonical_guid(bus_id):
            continuations.append(
                {
                    "purpose": "read the exact output Bus volume",
                    "output_bus_id": bus_id,
                    "next_command": gateway_copy.transaction_next_command(
                        "query-object",
                        [
                            "query-object",
                            *_query_return_scope_argv(args),
                            "--exact-id",
                            bus_id,
                            "--include",
                            "volume-db",
                        ],
                    ),
                }
            )
        return continuations
    if not relationships and exact_source and len(rows) == 1:
        event_id = rows[0].get("id")
        if rows[0].get("type") == "Event" and _canonical_guid(event_id):
            return [
                {
                    "purpose": "read the exact Event Action hop",
                    "source_event_id": event_id,
                    "next_command": gateway_copy.transaction_next_command(
                        "query-object",
                        [
                            "query-object",
                            *_query_return_scope_argv(args),
                            "--exact-id",
                            event_id,
                            "--relationship",
                            "event-actions",
                        ],
                    ),
                }
            ]
    if relationships != ("event-actions",):
        return []
    continuations: list[dict[str, Any]] = []
    for row in rows[:8]:
        target = row.get("target")
        target_id = target.get("id") if isinstance(target, Mapping) else None
        if not _canonical_guid(target_id):
            continue
        continuations.append(
            {
                "purpose": "inspect the exact Action target as a Sound routing hop",
                "source_action_id": row.get("id"),
                "target_id": target_id,
                "next_command": gateway_copy.transaction_next_command(
                    "query-object",
                    [
                        "query-object",
                        *_query_return_scope_argv(args),
                        "--exact-id",
                        target_id,
                        "--view",
                        "sound-routing-diagnostics",
                    ],
                ),
            }
        )
    return continuations
