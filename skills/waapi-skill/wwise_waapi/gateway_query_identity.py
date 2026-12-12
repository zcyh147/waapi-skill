"""Exact object selectors, result bounds and live identity checks."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_identity import _canonical_guid, _canonical_wwise_path, _normalize_wwise_identity_path
from .gateway_response import dispatch_call_summary


EXPANDING_QUERY_SELECTS = frozenset({"descendants", "ancestors", "referencesTo", "children"})


def _canonical_exact_query_request(args: argparse.Namespace) -> bool:
    """Trust exactness from parsed CLI fields, never by reparsing generated WAQL."""

    if args.where or args.select or args.take is not None:
        return False
    if args.path is not None:
        return _canonical_wwise_path(args.path)
    if args.object_id is not None:
        return _canonical_guid(args.object_id)
    return False


def _require_explicit_query_bound(args: argparse.Namespace) -> None:
    broad_source = (
        args.object_type is not None
        or getattr(args, "custom_kind_meaning", None) is not None
        or getattr(args, "query_type_selection", None) is not None
        or args.search is not None
        or args.query is not None
    )
    transformed = bool(args.select)
    if (broad_source or transformed) and args.take is None:
        raise GatewayInputError(
            "Broad query-object sources and --relationship traversal require an "
            "explicit --max-results bound."
        )


def _require_exact_identity_return_field(
    args: argparse.Namespace,
    return_fields: Sequence[str],
) -> None:
    """Keep an untransformed exact lookup independently identity-verifiable."""

    if args.select:
        return
    required_field: str | None = None
    source_option: str | None = None
    if args.path is not None:
        required_field = "path"
        source_option = "--path"
    elif args.object_id is not None:
        required_field = "id"
        source_option = "--object-id"
    if required_field is None or required_field in return_fields:
        return
    raise GatewayInputError(
        f"Exact {source_option} query-object lookups require --return-field {required_field} "
        "so the packaged gateway can verify the returned identity."
    )


def _query_result_maximum(args: argparse.Namespace) -> int | None:
    """Return the strongest applicable result bound for one closed query."""

    take = args.take
    exact_source = args.path is not None or args.object_id is not None
    expanding = any(value in EXPANDING_QUERY_SELECTS for value in (args.select or ()))
    semantic_maximum = 1 if exact_source and not expanding else None
    if take is None:
        return semantic_maximum
    if semantic_maximum is None:
        return take
    return min(take, semantic_maximum)


def _query_bound_summary(args: argparse.Namespace) -> dict[str, Any]:
    if args.take is not None:
        return {"mode": "take", "value": args.take}
    return {"mode": "exact-object"}


def validate_exact_query_identity(
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
    *,
    native_result: Mapping[str, Any] | None = None,
) -> None:
    """Reject a successful exact lookup whose returned identity drifted."""

    if args.select:
        return
    if args.path is not None:
        expected = _normalize_wwise_identity_path(args.path)
        mismatches = [
            {
                "index": index,
                "actual": row.get("path"),
            }
            for index, row in enumerate(rows)
            if _normalize_wwise_identity_path(row.get("path")) != expected
        ]
        identity_field = "path"
    elif args.object_id is not None:
        expected = args.object_id.casefold()
        mismatches = [
            {
                "index": index,
                "actual": row.get("id"),
            }
            for index, row in enumerate(rows)
            if not isinstance(row.get("id"), str)
            or not _canonical_guid(row.get("id"))
            or str(row.get("id")).casefold() != expected
        ]
        identity_field = "id"
    else:
        return
    if mismatches:
        raise GatewayResultShapeError(
            "query-object exact lookup returned an object with a different identity.",
            details={
                "command": "query-object",
                "identity_field": identity_field,
                "expected": args.path if args.path is not None else args.object_id,
                "mismatches": mismatches,
                **({"call": dispatch_call_summary(native_result), "native_observation": native_result["result"]} if native_result is not None else {}),
            },
        )


def validate_query_business_view_result(
    args: argparse.Namespace,
    rows: Sequence[Mapping[str, Any]],
) -> None:
    """Bind a high-level diagnostic view to its exact live object kind."""

    view = getattr(args, "business_view", None)
    if view != "sound-routing-diagnostics" or not rows:
        return
    if len(rows) != 1 or rows[0].get("type") != "Sound":
        raise GatewayResultShapeError(
            "sound-routing-diagnostics requires one exact live Sound object.",
            details={
                "command": "query-object --view sound-routing-diagnostics",
                "returned_count": len(rows),
                "returned_type": rows[0].get("type") if len(rows) == 1 else None,
                "repair": "select the exact Sound target before requesting this view",
            },
            error_code="QUERY_VIEW_OBJECT_KIND_MISMATCH",
        )
