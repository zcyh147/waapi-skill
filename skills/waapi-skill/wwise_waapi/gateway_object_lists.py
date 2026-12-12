"""Read bus lists and the Authoring selection with fixed identity projections."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.query import MAX_QUERY_TAKE, build_object_get_query
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .capabilities import CapabilityNotFoundError
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability
from .gateway_contracts import GET_SELECTED_URI
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_response import dispatch_call_summary, strict_object_get_rows
from .gateway_transport import GatewayConnection
from .object_query_schema import SELECTED_REQUIRED_RETURN_FIELDS


def selected_ui_boundary(result: Mapping[str, Any], *, live_info: Mapping[str, Any]) -> bool:
    if result.get("error_code") == "API_NOT_FOUND":
        return True
    unavailable_uri = "ak.wwise.unavailable"
    message = str(result.get("message") or "").casefold()
    error_code = str(result.get("error_code") or "").casefold()
    structured_uri = str(result.get("waapi_error_uri") or "").casefold()
    unavailable = (
        structured_uri == unavailable_uri
        or error_code == unavailable_uri
        or unavailable_uri in message
    )
    return unavailable and bool(live_info.get("isCommandLine"))


def strict_selected_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Require the exact documented selected-object success shape."""

    payload = result.get("result")
    if not isinstance(payload, Mapping):
        raise GatewayResultShapeError(
            "selected expected the successful WAAPI result to be a JSON object.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "actual_result_type": type(payload).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    rows = payload.get("objects")
    if not isinstance(rows, list):
        raise GatewayResultShapeError(
            "selected expected result.objects to be an array.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "actual_objects_type": type(rows).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    invalid_indices = [index for index, row in enumerate(rows) if not isinstance(row, Mapping)]
    if invalid_indices:
        raise GatewayResultShapeError(
            "selected expected every result.objects row to be a JSON object.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "invalid_row_indices": invalid_indices,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    invalid_field_rows = {
        index: [
            field
            for field in SELECTED_REQUIRED_RETURN_FIELDS
            if not isinstance(row.get(field), str) or not str(row.get(field)).strip()
        ]
        for index, row in enumerate(rows)
        if isinstance(row, Mapping)
    }
    invalid_field_rows = {
        index: fields for index, fields in invalid_field_rows.items() if fields
    }
    if invalid_field_rows:
        raise GatewayResultShapeError(
            "selected returned rows without id, name, type, and path strings.",
            details={
                "command": "selected",
                "required_string_fields": list(SELECTED_REQUIRED_RETURN_FIELDS),
                "invalid_rows": invalid_field_rows,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    return [dict(row) for row in rows]


def dispatch_buses(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    preview = build_object_get_query(
        type="Bus",
        take=MAX_QUERY_TAKE,
        return_fields=("id", "name", "type", "path"),
        version=detected_version,
    )
    envelope = preview.envelope
    result = gateway_dispatch.dispatch(
        dispatcher,
        envelope.uri,
        connection=connection,
        version=detected_version,
        args=envelope.args,
        options=envelope.options,
    )
    rows = (
        strict_object_get_rows(
            result,
            command="buses",
            maximum_rows=MAX_QUERY_TAKE,
            required_string_fields=("id", "name", "type", "path"),
        )
        if result.get("ok")
        else []
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "semantic_preview": preview.as_dict(),
        "query_bound": {
            "mode": "take",
            "value": MAX_QUERY_TAKE,
            "source": "fixed-command-default",
        },
        "call": dispatch_call_summary(result),
        "count": len(rows) if result.get("ok") else None,
        "buses": rows if result.get("ok") else None,
        "possibly_truncated": (
            len(rows) == MAX_QUERY_TAKE if result.get("ok") else None
        ),
        "agent_result": rows if result.get("ok") else None,
    }


def dispatch_selected(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    return_fields = SELECTED_REQUIRED_RETURN_FIELDS
    request_validation = None
    try:
        selected_capability = live_capability(
            detected_version,
            GET_SELECTED_URI,
            live_info=live_info,
        )
    except CapabilityNotFoundError:
        # Preserve the existing explicit absent-from-manifest boundary and
        # its dispatcher evidence for versions without this reflected API.
        pass
    else:
        if (
            selected_capability.preferred_route != "fixed_command"
            or "selected" not in selected_capability.fixed_commands
        ):
            raise GatewayInputError(
                f"{GET_SELECTED_URI} is not bound to the packaged selected route "
                f"in Wwise {detected_version}"
            )
        request_validation = validate_semantic_payload(
            GET_SELECTED_URI,
            {},
            {"return": list(return_fields)},
            version=detected_version,
        )
    result = gateway_dispatch.dispatch(
        dispatcher,
        GET_SELECTED_URI,
        connection=connection,
        version=detected_version,
        args={},
        options={"return": list(return_fields)},
    )
    if not result.get("ok") and selected_ui_boundary(result, live_info=live_info):
        absent = result.get("error_code") == "API_NOT_FOUND"
        return {
            "ok": True,
            "status": "unsupported_boundary",
            **common,
            "api_attempted": GET_SELECTED_URI,
            "call": dispatch_call_summary(result),
            "return_fields": list(return_fields),
            "schema_validation": {
                "request": (
                    request_validation.as_dict()
                    if request_validation is not None
                    else None
                ),
                "result": None,
            },
            "message": (
                "ak.wwise.ui.getSelectedObjects is absent from this version's packaged manifest."
                if absent
                else (
                    "The connected Wwise instance is command-line/headless, so "
                    "ak.wwise.ui.getSelectedObjects is unavailable."
                )
            ),
            "count": None,
            "objects": None,
        }
    rows = strict_selected_rows(result) if result.get("ok") else []
    result_validation = (
        validate_semantic_result(
            GET_SELECTED_URI,
            result.get("result"),
            version=detected_version,
        )
        if result.get("ok")
        else None
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "api_attempted": GET_SELECTED_URI,
        "call": dispatch_call_summary(result),
        "return_fields": list(return_fields),
        "schema_validation": {
            "request": (
                request_validation.as_dict()
                if request_validation is not None
                else None
            ),
            "result": (
                result_validation.as_dict()
                if result_validation is not None
                else None
            ),
        },
        "count": len(rows) if result.get("ok") else None,
        "objects": rows if result.get("ok") else None,
        "agent_result": rows if result.get("ok") else None,
    }
