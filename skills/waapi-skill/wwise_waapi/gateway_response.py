"""Bounded dispatch evidence and strict row, project and host response contracts."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .gateway_contracts import PROJECT_IDENTITY_FIELDS
from .gateway_errors import GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .versions import version_key_from_get_info


def dispatch_call_summary(result: Mapping[str, Any]) -> dict[str, Any]:
    """Keep audit identity and evidence without duplicating a potentially huge WAAPI result."""

    keys = (
        "api",
        "item_type",
        "category",
        "version",
        "ok",
        "dry_run",
        "risk_level",
        "error_code",
        "message",
        "details",
        "waapi_error_uri",
        "waapi_error_details",
        "normalization",
        "evidence_path",
        "timeout",
    )
    summary = {key: result.get(key) for key in keys if key in result}
    if "normalization" in result and result.get("result") == {"return": []}:
        summary["result"] = {"return": []}
    return summary


def strict_call_result_mapping(
    result: Mapping[str, Any],
    *,
    command: str,
    error_code: str,
) -> dict[str, Any]:
    """Require a successful call result to be one JSON object."""

    payload = result.get("result")
    if not isinstance(payload, Mapping):
        raise GatewayResultShapeError(
            f"{command} expected the successful WAAPI result to be a JSON object.",
            details={
                "command": command,
                "expected": "object",
                "actual_result_type": type(payload).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    return dict(payload)


def strict_object_get_rows(
    result: Mapping[str, Any],
    *,
    command: str,
    maximum_rows: int | None = None,
    required_string_fields: Sequence[str] = (),
    error_code: str = "INVALID_QUERY_RESULT",
) -> list[dict[str, Any]]:
    """Validate the public object.get result shape without converting drift to absence."""

    payload = result.get("result")
    if not isinstance(payload, Mapping):
        raise GatewayResultShapeError(
            f"{command} expected object.get result to be a JSON object.",
            details={
                "command": command,
                "expected": {"return": "array<object>"},
                "actual_result_type": type(payload).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    rows = payload.get("return")
    if not isinstance(rows, list):
        raise GatewayResultShapeError(
            f"{command} expected object.get result.return to be an array.",
            details={
                "command": command,
                "expected": {"return": "array<object>"},
                "actual_return_type": type(rows).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    invalid_indices = [index for index, row in enumerate(rows) if not isinstance(row, Mapping)]
    if invalid_indices:
        raise GatewayResultShapeError(
            f"{command} expected every object.get result.return row to be a JSON object.",
            details={
                "command": command,
                "expected": {"return": "array<object>"},
                "invalid_row_indices": invalid_indices,
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    if maximum_rows is not None and len(rows) > maximum_rows:
        raise GatewayResultShapeError(
            f"{command} returned {len(rows)} rows, exceeding its maximum of {maximum_rows}.",
            details={
                "command": command,
                "maximum_rows": maximum_rows,
                "actual_count": len(rows),
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    invalid_field_rows = {
        index: [
            field
            for field in required_string_fields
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
            f"{command} returned rows without the required string fields.",
            details={
                "command": command,
                "required_string_fields": list(required_string_fields),
                "invalid_rows": invalid_field_rows,
                "evidence_path": result.get("evidence_path"),
            },
            error_code=error_code,
        )
    return [dict(row) for row in rows]


def require_single_result_row(
    rows: Sequence[Mapping[str, Any]],
    *,
    command: str,
    error_code: str,
) -> dict[str, Any]:
    if len(rows) != 1:
        raise GatewayResultShapeError(
            f"{command} expected exactly one row, received {len(rows)}.",
            details={
                "command": command,
                "expected_count": 1,
                "actual_count": len(rows),
            },
            error_code=error_code,
        )
    return dict(rows[0])


def require_project_identity(
    value: Mapping[str, Any],
    *,
    command: str,
    error_code: str = "INVALID_PROJECT_RESULT",
) -> dict[str, Any]:
    """Require the stable canonical-id/name/path identity shared by all supported versions."""

    project = dict(value)
    invalid_fields: list[str] = []
    if not _canonical_guid(project.get("id")):
        invalid_fields.append("id")
    invalid_fields.extend(
        field
        for field in ("name", "path")
        if not isinstance(project.get(field), str) or not str(project.get(field)).strip()
    )
    if invalid_fields:
        raise GatewayResultShapeError(
            f"{command} requires a canonical project GUID and non-empty name and path fields.",
            details={
                "command": command,
                "required_fields": list(PROJECT_IDENTITY_FIELDS),
                "id_format": "{8-4-4-4-12}",
                "invalid_fields": invalid_fields,
            },
            error_code=error_code,
        )
    return project


def require_status_info(
    value: Mapping[str, Any],
    *,
    expected_version: str,
) -> dict[str, Any]:
    """Require the stable getInfo fields used by the public status contract."""

    info = dict(value)
    invalid_fields: list[str] = []
    if not isinstance(info.get("displayName"), str) or not str(info.get("displayName")).strip():
        invalid_fields.append("displayName")
    if not isinstance(info.get("isCommandLine"), bool):
        invalid_fields.append("isCommandLine")
    actual_version: str | None = None
    if not isinstance(info.get("version"), Mapping):
        invalid_fields.append("version")
    else:
        try:
            actual_version = version_key_from_get_info(info)
        except (TypeError, ValueError):
            invalid_fields.append("version")
    if invalid_fields:
        raise GatewayResultShapeError(
            "status getInfo requires displayName, isCommandLine, and version fields.",
            details={
                "command": "status getInfo",
                "required_fields": ["displayName", "isCommandLine", "version"],
                "invalid_fields": invalid_fields,
            },
            error_code="INVALID_STATUS_RESULT",
        )
    if actual_version != expected_version:
        raise GatewayResultShapeError(
            "status getInfo version does not match the detected live version.",
            details={
                "command": "status getInfo",
                "expected_version": expected_version,
                "actual_version": actual_version,
            },
            error_code="INVALID_STATUS_RESULT",
        )
    return info
